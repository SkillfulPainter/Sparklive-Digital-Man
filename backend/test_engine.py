from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from backend.avatar_renderer import AvatarRenderer
from backend.engine import EventHub, LiveEngine, PlannedSegment
from backend.schemas import (
    AvatarBackendSwitchRequest,
    DirectorPlan,
    HostScript,
    LiveSegment,
    PlaybackEventRequest,
    PlaybackPauseRequest,
    Product,
    VoiceSwitchRequest,
)


def make_product() -> Product:
    return Product(
        id="product-1",
        name="Test Product",
        category="test",
        summary="summary",
        detail="detail",
        highlights=["highlight"],
        use_cases=["use case"],
        audience=["audience"],
        talk_minutes=15,
    )


def make_segment(segment_id: str, duration: float, epoch: int = 0, sequence: int = 1) -> LiveSegment:
    return LiveSegment(
        id=segment_id,
        product_id="product-1",
        speaker="host",
        subtitle=segment_id,
        spoken_text=segment_id,
        duration_seconds=duration,
        created_at=datetime.now(timezone.utc),
        timeline_epoch=epoch,
        sequence=sequence,
    )


class LiveEnginePlaybackTests(unittest.IsolatedAsyncioTestCase):
    def make_engine(self) -> LiveEngine:
        stepfun = Mock()
        stepfun.close = AsyncMock()
        renderer = Mock()
        renderer.set_backend = Mock()
        with patch("backend.engine.StepFunClient", return_value=stepfun), patch(
            "backend.engine.AvatarRenderer", return_value=renderer
        ):
            return LiveEngine([make_product()], EventHub())

    async def test_pause_freezes_playout_without_clearing_generation_or_buffer(self) -> None:
        engine = self.make_engine()
        current = make_segment("current", 20)
        queued = make_segment("queued", 12, sequence=2)
        engine.runtime.current_segment = current
        engine.runtime.current_segment_position_seconds = 2.0
        engine.runtime.current_segment_started_at = time.monotonic() - 2.0
        engine._ready_segments.append(queued)
        generation_task = asyncio.create_task(asyncio.sleep(60))
        engine._generation_tasks[1] = generation_task  # type: ignore[assignment]

        await engine.pause(
            PlaybackPauseRequest(segment_id="current", position_seconds=4.25, timeline_epoch=0)
        )

        self.assertTrue(engine.runtime.paused)
        self.assertEqual(engine.runtime.playback_state, "paused")
        self.assertEqual(engine.runtime.current_segment_position_seconds, 4.25)
        self.assertEqual(list(engine._ready_segments), [queued])
        self.assertFalse(generation_task.cancelled())
        self.assertFalse(generation_task.done())

        await engine.resume()
        self.assertFalse(engine.runtime.paused)
        self.assertEqual(engine.runtime.playback_state, "playing")
        self.assertIsNotNone(engine.runtime.current_segment_started_at)

        generation_task.cancel()
        await asyncio.gather(generation_task, return_exceptions=True)
        engine._generation_tasks.clear()

    async def test_prefetch_uses_buffer_seconds_as_backpressure(self) -> None:
        engine = self.make_engine()
        engine._buffer_target_seconds = 10
        engine._ready_segments.extend(
            [make_segment("one", 6), make_segment("two", 5, sequence=2)]
        )

        await engine._ensure_prefetching()

        self.assertEqual(engine.runtime.producer_state, "buffer_full")
        self.assertEqual(engine._generation_tasks, {})
        self.assertEqual(engine.snapshot().buffered_seconds, 11)

    async def test_low_buffer_uses_fast_planner_without_llm_roundtrip(self) -> None:
        engine = self.make_engine()
        engine._stepfun.run_director = AsyncMock(side_effect=AssertionError("director should not run"))  # type: ignore[method-assign]
        engine._stepfun.run_host = AsyncMock(side_effect=AssertionError("host should not run"))  # type: ignore[method-assign]

        planned = await engine._plan_segment(1, None)

        self.assertIsNotNone(planned)
        self.assertEqual(engine._stepfun.run_director.await_count, 0)  # type: ignore[attr-defined]
        self.assertEqual(engine._stepfun.run_host.await_count, 0)  # type: ignore[attr-defined]
        self.assertIn("先讲", planned.director_plan.markdown)
        self.assertIn("收口", planned.director_plan.markdown)
        self.assertTrue(planned.spoken_text)

    async def test_each_normal_turn_uses_the_full_product_dialogue(self) -> None:
        engine = self.make_engine()
        engine._initial_buffer_seconds = 0
        engine._stepfun.run_director = AsyncMock(
            side_effect=[DirectorPlan(markdown="第一轮导播"), DirectorPlan(markdown="第二轮导播")]
        )
        engine._stepfun.run_host = AsyncMock(
            side_effect=[HostScript(markdown="第一轮主播"), HostScript(markdown="第二轮主播")]
        )

        first = await engine._plan_segment(1, None)
        second = await engine._plan_segment(2, None)

        self.assertEqual(first.spoken_text, "第一轮主播")
        self.assertEqual(second.spoken_text, "第二轮主播")
        director_calls = engine._stepfun.run_director.await_args_list  # type: ignore[attr-defined]
        host_calls = engine._stepfun.run_host.await_args_list  # type: ignore[attr-defined]
        self.assertEqual(director_calls[0].kwargs["history"], [])
        self.assertIn("第一轮主播", director_calls[1].kwargs["history"][-1]["content"])
        self.assertEqual(host_calls[0].kwargs["history"], [])
        self.assertIn("第一轮导播", host_calls[1].kwargs["history"][-2]["content"])

        engine._conversation.discard_pending()

    async def test_paused_playout_continues_filling_the_ready_buffer(self) -> None:
        engine = self.make_engine()
        engine.hub.broadcast = AsyncMock()  # type: ignore[method-assign]
        await engine.pause()
        engine._max_parallel_generations = 1
        generated = make_segment("generated-while-paused", 8)
        engine._generate_segment = AsyncMock(return_value=generated)  # type: ignore[method-assign]

        await engine._ensure_prefetching()
        await asyncio.sleep(0)
        await engine._harvest_prefetch(wait=True)

        self.assertEqual(list(engine._ready_segments), [generated])
        engine._generate_segment.assert_awaited_once_with(publish=False, generation_order=1)  # type: ignore[attr-defined]
        self.assertTrue(
            any(call.args[0]["type"] == "segment_ready" for call in engine.hub.broadcast.await_args_list)  # type: ignore[attr-defined]
        )

    async def test_repeated_resume_does_not_restart_current_segment_clock(self) -> None:
        engine = self.make_engine()
        engine.runtime.current_segment = make_segment("current", 20)
        started_at = time.monotonic() - 3
        engine.runtime.current_segment_started_at = started_at

        await engine.resume()

        self.assertEqual(engine.runtime.current_segment_started_at, started_at)

    async def test_forced_line_is_queued_without_replacing_current_playout(self) -> None:
        engine = self.make_engine()
        current = make_segment("current", 20)
        forced = make_segment("forced", 8)
        engine.runtime.current_segment = current
        engine._generate_segment = AsyncMock(return_value=forced)  # type: ignore[method-assign]

        result = await engine.force_next_turn("forced")

        self.assertEqual(result, forced)
        self.assertEqual(engine.runtime.current_segment, current)
        self.assertEqual(list(engine._ready_segments), [forced])
        engine._generate_segment.assert_awaited_once_with(forced_text="forced", publish=False)  # type: ignore[attr-defined]

    async def test_playback_controller_acknowledges_started_position_and_ended(self) -> None:
        engine = self.make_engine()
        segment = make_segment("current", 20)
        engine.runtime.current_segment = segment
        engine.runtime.current_segment_started_at = time.monotonic()

        await engine.report_playback(
            PlaybackEventRequest(
                event="started",
                segment_id=segment.id,
                timeline_epoch=0,
                client_id="client-a",
                position_seconds=2,
            )
        )
        self.assertEqual(engine.runtime.playback_controller_id, "client-a")
        self.assertEqual(engine.runtime.current_segment_position_seconds, 2)

        await engine.report_playback(
            PlaybackEventRequest(
                event="ended",
                segment_id=segment.id,
                timeline_epoch=0,
                client_id="client-b",
                position_seconds=20,
            )
        )
        self.assertEqual(engine.runtime.current_segment_position_seconds, 2)

        await engine.report_playback(
            PlaybackEventRequest(
                event="position",
                segment_id=segment.id,
                timeline_epoch=0,
                client_id="client-a",
                position_seconds=7.5,
            )
        )
        self.assertEqual(engine.runtime.current_segment_position_seconds, 7.5)

        await engine.report_playback(
            PlaybackEventRequest(
                event="ended",
                segment_id=segment.id,
                timeline_epoch=0,
                client_id="client-a",
                position_seconds=19.8,
            )
        )
        self.assertEqual(engine.runtime.current_segment_position_seconds, 20)
        self.assertIsNone(engine.runtime.current_segment_started_at)
        self.assertTrue(engine._playback_signal.is_set())

    async def test_timeline_reset_is_the_destructive_operation(self) -> None:
        engine = self.make_engine()
        engine.runtime.current_segment = make_segment("current", 20)
        engine.runtime.current_segment_started_at = time.monotonic()
        engine._ready_segments.append(make_segment("queued", 10, sequence=2))

        await engine._invalidate_timeline("test")

        self.assertEqual(engine.runtime.timeline_epoch, 1)
        self.assertIsNone(engine.runtime.current_segment)
        self.assertEqual(list(engine._ready_segments), [])
        self.assertEqual(engine.runtime.current_segment_position_seconds, 0)
        engine._avatar_renderer.abort.assert_called_once()

    async def test_avatar_backend_switch_invalidates_timeline_and_updates_renderer(self) -> None:
        engine = self.make_engine()
        engine.hub.broadcast = AsyncMock()  # type: ignore[method-assign]
        engine.runtime.current_segment = make_segment("current", 20)
        engine._ready_segments.append(make_segment("queued", 10, sequence=2))

        await engine.set_avatar_backend(AvatarBackendSwitchRequest(backend="live2d"))

        self.assertEqual(engine.runtime.timeline_epoch, 1)
        self.assertIsNone(engine.runtime.current_segment)
        self.assertEqual(list(engine._ready_segments), [])
        engine._avatar_renderer.set_backend.assert_called_once_with("live2d")
        engine._avatar_renderer.abort.assert_called_once()
        self.assertGreaterEqual(engine.hub.broadcast.await_count, 2)  # type: ignore[attr-defined]

    async def test_voice_switch_invalidates_timeline_and_updates_active_voice(self) -> None:
        engine = self.make_engine()
        voice = Mock(id="custom-voice", label="自定义音色")
        engine.hub.broadcast = AsyncMock()  # type: ignore[method-assign]
        engine._voices.active_voice = Mock(return_value=Mock(id="default"))  # type: ignore[method-assign]
        engine._voices.set_active = Mock(return_value=voice)  # type: ignore[method-assign]
        engine.runtime.current_segment = make_segment("current", 20)
        engine._ready_segments.append(make_segment("queued", 10, sequence=2))

        result = await engine.set_voice(VoiceSwitchRequest(voice_id="custom-voice"))

        self.assertTrue(result.ok)
        self.assertEqual(engine.runtime.timeline_epoch, 1)
        self.assertIsNone(engine.runtime.current_segment)
        self.assertEqual(list(engine._ready_segments), [])
        engine._voices.set_active.assert_called_once_with("custom-voice")  # type: ignore[attr-defined]
        engine._avatar_renderer.abort.assert_called_once()

    async def test_prefetch_harvest_preserves_generation_order(self) -> None:
        engine = self.make_engine()
        engine.hub.broadcast = AsyncMock()  # type: ignore[method-assign]
        first = asyncio.get_running_loop().create_future()
        second = asyncio.get_running_loop().create_future()
        second.set_result(make_segment("second", 8))
        engine._generation_tasks = {1: first, 2: second}  # type: ignore[assignment]

        await engine._harvest_prefetch()
        self.assertEqual(list(engine._ready_segments), [])

        first.set_result(make_segment("first", 8))
        await engine._harvest_prefetch()
        self.assertEqual([segment.id for segment in engine._ready_segments], ["first", "second"])

    async def test_tts_overlaps_while_avatar_rendering_stays_ordered(self) -> None:
        engine = self.make_engine()
        first_tts_started = asyncio.Event()
        second_tts_started = asyncio.Event()

        def draft(order: int) -> PlannedSegment:
            text = "first" if order == 1 else "second"
            plan = DirectorPlan(markdown="focus")
            script = HostScript(markdown=text)
            return PlannedSegment(
                generation_order=order,
                generation_epoch=0,
                product=make_product(),
                director_plan=plan,
                host_script=script,
                spoken_text=text,
                subtitle=text,
                audio_name=f"{text}.mp3",
                started_at=time.monotonic(),
                timings={"director": 0, "host": 0, "tts": 0, "avatar": 0},
                forced=False,
            )

        async def plan_segment(order: int, _forced_text: str | None) -> PlannedSegment:
            return draft(order)

        async def synthesize(text: str, output_path, **_kwargs):
            if text == "first":
                first_tts_started.set()
                await asyncio.wait_for(second_tts_started.wait(), timeout=1)
            else:
                await asyncio.wait_for(first_tts_started.wait(), timeout=1)
                second_tts_started.set()
            return output_path, 8.0, "test"

        engine._plan_segment = AsyncMock(side_effect=plan_segment)  # type: ignore[method-assign]
        engine._stepfun.synthesize_tts = AsyncMock(side_effect=synthesize)
        engine._voices.active_voice_value = Mock(return_value="custom-voice")  # type: ignore[method-assign]
        engine._avatar_renderer.render.return_value = None

        first, second = await asyncio.gather(
            engine._generate_segment(publish=False, generation_order=1),
            engine._generate_segment(publish=False, generation_order=2),
        )

        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        rendered_texts = [call.args[2] for call in engine._avatar_renderer.render.call_args_list]
        self.assertEqual(rendered_texts, ["first", "second"])
        for call in engine._stepfun.synthesize_tts.await_args_list:
            self.assertEqual(call.kwargs["voice"], "custom-voice")


class AvatarRendererTests(unittest.TestCase):
    def test_live2d_status_and_render_bypass_video_renderer(self) -> None:
        with patch("backend.avatar_renderer.AVATAR_BACKEND", "live2d"):
            renderer = AvatarRenderer()

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "speech.wav"
            audio_path.write_bytes(b"RIFF")
            with patch("backend.avatar_renderer.subprocess.run") as run_mock:
                result = renderer.render(audio_path, "segment-1", "hello")

        self.assertIsNotNone(result)
        self.assertEqual(result.backend, "live2d")
        self.assertEqual(result.video_url, "")
        self.assertIsNone(result.video_path)
        self.assertEqual(renderer.selected_backend_label(), "live2d")
        status = renderer.status()
        self.assertTrue(status["live2d_ready"])
        self.assertEqual(status["live2d_missing"], [])
        self.assertEqual(status["selected_backend"], "live2d")
        self.assertEqual(status["backend_candidates"], ["live2d"])
        run_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
