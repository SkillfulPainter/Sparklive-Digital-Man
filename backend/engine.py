from __future__ import annotations

import asyncio
import json
import random
import re
import shutil
import subprocess
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.avatar_renderer import AVATAR_VIDEO_DIR, AvatarRenderer
from backend.config import (
    AUDIO_DIR,
    AUDIENCE_MAX_INTERVAL,
    AUDIENCE_MIN_INTERVAL,
    DATA_DIR,
    LIVE_BUFFER_TARGET_SECONDS,
    LIVE_ESTIMATED_SEGMENT_SECONDS,
    LIVE_INITIAL_BUFFER_SECONDS,
    LIVE_MAX_PARALLEL_GENERATIONS,
    MEDIA_RETENTION_HOURS,
    MEDIA_RETENTION_MAX_FILES,
    PLAYBACK_CONTROLLER_TIMEOUT_SECONDS,
    STEPFUN_TTS_MODEL,
)
from backend.conversation import LiveProductConversation, format_comments
from backend.products import save_products
from backend.prompts import (
    build_audience_user_prompt,
    build_director_user_prompt,
    build_host_user_prompt,
    build_product_markdown,
    fallback_audience_comment,
    fallback_director_markdown,
    fallback_host_text,
)
from backend.schemas import (
    AvatarBackendSwitchRequest,
    CommentCreateRequest,
    ControlResponse,
    DirectorPlan,
    HostScript,
    LiveSegment,
    LiveStateSnapshot,
    PlaybackEventRequest,
    PlaybackPauseRequest,
    Product,
    VoiceCloneRequest,
    VoiceListResponse,
    VoiceProfile,
    VoiceSwitchRequest,
    ViewerComment,
)
from backend.stepfun_client import StepFunClient
from backend.voices import VoiceStore, slugify


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ts() -> str:
    return utcnow().strftime("%Y%m%d%H%M%S")


def limit_spoken_text(text: str, max_chars: int = 150) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    clean = re.sub(r"([。！？!?])\1+", r"\1", clean)
    if len(clean) <= max_chars:
        return clean
    parts = re.split(r"(?<=[。！？!?])", clean)
    selected: list[str] = []
    count = 0
    for part in parts:
        if not part:
            continue
        if selected and count + len(part) > max_chars:
            break
        selected.append(part)
        count += len(part)
    if selected:
        return "".join(selected)
    return clean[:max_chars].rstrip("，、；：") + "。"


class EventHub:
    def __init__(self) -> None:
        self._clients: set[Any] = set()

    async def connect(self, websocket: Any) -> None:
        await websocket.accept()
        self._clients.add(websocket)

    def disconnect(self, websocket: Any) -> None:
        self._clients.discard(websocket)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        stale: list[Any] = []
        message = json.dumps(payload, ensure_ascii=False, default=str)
        for websocket in list(self._clients):
            try:
                await websocket.send_text(message)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self._clients.discard(websocket)


@dataclass
class LiveRuntimeState:
    running: bool = True
    paused: bool = False
    current_product_index: int = 0
    product_elapsed_seconds: float = 0.0
    last_segment_at: float = 0.0
    next_audience_at: float = field(default_factory=lambda: time.monotonic() + random.uniform(8, 18))
    viewer_count: int = 128
    comment_count: int = 0
    queue_depth: int = 0
    last_director_note: str = ""
    last_host_line: str = ""
    last_subtitle: str = ""
    latest_segment: LiveSegment | None = None
    current_plan: DirectorPlan | None = None
    current_segment: LiveSegment | None = None
    current_segment_position_seconds: float = 0.0
    current_segment_started_at: float | None = None
    timeline_epoch: int = 0
    playback_state: str = "playing"
    producer_state: str = "running"
    playback_controller_id: str = ""
    playback_controller_seen_at: float = 0.0
    recent_comments: deque[ViewerComment] = field(default_factory=lambda: deque(maxlen=16))
    generation_metrics: deque[dict[str, float]] = field(default_factory=lambda: deque(maxlen=20))


@dataclass
class PlannedSegment:
    generation_order: int
    generation_epoch: int
    product: Product
    director_plan: DirectorPlan
    host_script: HostScript
    spoken_text: str
    subtitle: str
    audio_name: str
    started_at: float
    timings: dict[str, float]
    forced: bool


class AudienceSimulator:
    def should_generate(self) -> bool:
        return random.random() >= 0.7


class LiveEngine:
    def __init__(self, products: list[Product], hub: EventHub) -> None:
        self.products = products
        self.hub = hub
        self.runtime = LiveRuntimeState()
        self._lock = asyncio.Lock()
        self._planning_lock = asyncio.Lock()
        self._avatar_turn = asyncio.Condition()
        self._playback_signal = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._generation_tasks: dict[int, asyncio.Task[LiveSegment | None]] = {}
        self._ready_segments: deque[LiveSegment] = deque()
        self._generation_epoch = 0
        self._next_generation_order = 1
        self._next_avatar_order = 1
        self._skipped_avatar_orders: set[int] = set()
        self._needs_prebuffer = True
        self._initial_buffer_seconds = max(1.0, LIVE_INITIAL_BUFFER_SECONDS)
        self._buffer_target_seconds = max(self._initial_buffer_seconds, LIVE_BUFFER_TARGET_SECONDS)
        self._max_ready_segments = 12
        self._max_parallel_generations = LIVE_MAX_PARALLEL_GENERATIONS
        self._estimated_segment_seconds = LIVE_ESTIMATED_SEGMENT_SECONDS
        self._segment_sequence = 0
        self._stop = asyncio.Event()
        self._conversation = LiveProductConversation()
        self._context_segment_orders: dict[str, int] = {}
        self._stepfun = StepFunClient()
        self._voices = VoiceStore()
        self._avatar_renderer = AvatarRenderer()
        self._audience = AudienceSimulator()
        self._audio_dir = AUDIO_DIR
        self._generated_since_cleanup = 0

    def snapshot(self) -> LiveStateSnapshot:
        product = self.current_product
        current_position = self._current_segment_position()
        elapsed = self.runtime.product_elapsed_seconds + current_position
        remaining = max(0.0, product.talk_minutes * 60 - elapsed)
        return LiveStateSnapshot(
            running=self.runtime.running,
            paused=self.runtime.paused,
            current_product_id=product.id,
            current_product_name=product.name,
            product_index=self.runtime.current_product_index,
            product_elapsed_seconds=elapsed,
            product_remaining_seconds=remaining,
            viewer_count=self.runtime.viewer_count,
            comment_count=self.runtime.comment_count,
            last_director_note=self.runtime.last_director_note,
            last_host_line=self.runtime.last_host_line,
            last_subtitle=self.runtime.last_subtitle,
            next_audience_in_seconds=max(0.0, self.runtime.next_audience_at - time.monotonic()),
            latest_segment=self.runtime.latest_segment,
            queue_depth=self.runtime.queue_depth,
            generation_stats=self._generation_stats(),
            recent_comments=list(self.runtime.recent_comments),
            current_plan=self.runtime.current_plan,
            timeline_epoch=self.runtime.timeline_epoch,
            playback_state=self.runtime.playback_state,
            producer_state=self.runtime.producer_state,
            buffered_seconds=self._ready_buffer_seconds(),
            buffer_target_seconds=self._buffer_target_seconds,
            current_segment_id=self.runtime.current_segment.id if self.runtime.current_segment else "",
            current_segment_position_seconds=current_position,
            upcoming_segments=list(self._ready_segments)[:4],
            playback_controlled=bool(self.runtime.playback_controller_id),
        )

    def avatar_status(self) -> dict[str, object]:
        return self._avatar_renderer.status()

    def voice_status(self) -> VoiceListResponse:
        return self._voices.list_response()

    @property
    def current_product(self) -> Product:
        if not self.products:
            return Product(
                id="placeholder",
                name="待配置商品",
                category="placeholder",
                summary="请先在管理页配置商品。",
                detail="当前商品库为空。",
                highlights=["去管理页添加商品"],
                use_cases=["补齐商品信息后恢复正常直播"],
                audience=["管理员"],
                cta="",
                talk_minutes=15,
                talk_style="",
            )
        return self.products[self.runtime.current_product_index % len(self.products)]

    async def start(self) -> None:
        if self._task is None:
            await asyncio.to_thread(self._cleanup_media_cache, set())
            self._task = asyncio.create_task(self._run_loop())
            await self._emit_state("started")

    async def stop(self) -> None:
        self._stop.set()
        self._cancel_generation_tasks()
        self._avatar_renderer.abort()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._avatar_renderer.close()
        await self._stepfun.close()

    async def pause(self, request: PlaybackPauseRequest | None = None) -> ControlResponse:
        if self.runtime.paused:
            return ControlResponse(ok=True, message="已经暂停")
        self._freeze_current_segment(request)
        self.runtime.paused = True
        self.runtime.playback_state = "paused"
        self._playback_signal.set()
        await self._emit_state("paused")
        return ControlResponse(ok=True, message="已暂停")

    async def resume(self) -> ControlResponse:
        if not self.runtime.paused:
            self.runtime.running = True
            self.runtime.playback_state = "playing"
            return ControlResponse(ok=True, message="正在直播")
        self.runtime.paused = False
        self.runtime.running = True
        self.runtime.playback_state = "playing"
        if self.runtime.current_segment is not None:
            self.runtime.current_segment_started_at = time.monotonic()
        self._needs_prebuffer = self.runtime.current_segment is None and not self._ready_segments
        self._playback_signal.set()
        await self._emit_state("resumed")
        return ControlResponse(ok=True, message="已继续")

    async def report_playback(self, request: PlaybackEventRequest) -> ControlResponse:
        segment = self.runtime.current_segment
        if request.timeline_epoch != self.runtime.timeline_epoch or segment is None or request.segment_id != segment.id:
            return ControlResponse(ok=True, message="已忽略过期播放事件")
        claim = request.event == "started"
        if not self._accept_playback_client(request.client_id, claim=claim):
            return ControlResponse(ok=True, message="已忽略非控制端播放事件")

        position = min(max(0.0, request.position_seconds), max(0.0, float(segment.duration_seconds)))
        if request.event == "ended":
            position = max(0.0, float(segment.duration_seconds))
        self.runtime.current_segment_position_seconds = position
        self.runtime.current_segment_started_at = None if self.runtime.paused or request.event == "ended" else time.monotonic()
        if request.event == "ended":
            self._playback_signal.set()
        return ControlResponse(ok=True, message="播放进度已同步")

    async def next_product(self) -> ControlResponse:
        async with self._lock:
            await self._invalidate_timeline("product_switched")
            await self._switch_product()
            await self._emit_state("product_switched")
        return ControlResponse(ok=True, message="已切换到下一个商品")

    async def set_products(self, products: list[Product]) -> ControlResponse:
        async with self._lock:
            previous_product_id = self.current_product.id
            await self._invalidate_timeline("products_saved")
            self.products = products or [self.current_product]
            save_products(self.products)
            self.runtime.current_product_index %= max(1, len(self.products))
            if self.current_product.id != previous_product_id:
                self._conversation.clear()
            await self._emit_state("products_saved")
        return ControlResponse(ok=True, message="商品已保存")

    async def set_avatar_backend(self, request: AvatarBackendSwitchRequest) -> ControlResponse:
        backend = request.backend.strip().lower()
        async with self._lock:
            if getattr(self._avatar_renderer, "backend", "").strip().lower() == backend:
                return ControlResponse(ok=True, message="数字人模式未变化")
            self._avatar_renderer.set_backend(backend)
            await self._invalidate_timeline("avatar_backend_switched")
            await self._emit_state("avatar_backend_switched")
        return ControlResponse(ok=True, message="数字人模式已切换")

    async def set_voice(self, request: VoiceSwitchRequest) -> ControlResponse:
        async with self._lock:
            current = self._voices.active_voice()
            if current and current.id == request.voice_id:
                return ControlResponse(ok=True, message="音色未变化")
            try:
                voice = self._voices.set_active(request.voice_id)
            except KeyError:
                return ControlResponse(ok=False, message="音色不存在")
            await self._invalidate_timeline("voice_switched")
            await self._emit_state("voice_switched")
        return ControlResponse(ok=True, message=f"已切换音色：{voice.label}")

    async def clone_voice(self, request: VoiceCloneRequest) -> VoiceProfile:
        source_path = Path(request.source_path).expanduser()
        if not source_path.is_file():
            raise FileNotFoundError(f"voice source not found: {source_path}")
        sample_path = await asyncio.to_thread(self._extract_voice_sample, request, source_path)
        model = request.model.strip() or STEPFUN_TTS_MODEL
        voice_id = await self._stepfun.clone_voice(
            sample_path,
            label=request.label,
            model=model,
            text=request.text,
        )
        async with self._lock:
            profile = self._voices.upsert_cloned(
                label=request.label,
                voice=voice_id,
                model=model,
                source_path=str(source_path),
                sample_path=str(sample_path),
                transcript=request.text.strip(),
            )
            await self._invalidate_timeline("voice_cloned")
            await self._emit_state("voice_cloned")
        return profile

    async def add_comment(self, request: CommentCreateRequest) -> ViewerComment:
        comment = ViewerComment(
            id=uuid.uuid4().hex,
            user=request.user.strip() or "观众",
            text=request.text.strip(),
            created_at=utcnow(),
        )
        async with self._lock:
            self.runtime.recent_comments.append(comment)
            self._conversation.add_comment(comment)
            self.runtime.comment_count += 1
            await self.hub.broadcast({"type": "comment", "payload": comment.model_dump(mode="json")})
            await self._emit_state("comment")
        return comment

    async def force_speak(self, text: str) -> LiveSegment:
        return await self.force_next_turn(text)

    async def set_director_note(self, text: str) -> ControlResponse:
        async with self._lock:
            self.runtime.last_director_note = limit_spoken_text(text, 80) or "导播备注已更新"
            await self._emit_state("director_note")
        return ControlResponse(ok=True, message="导播备注已更新，未合成语音")

    async def _emit_state(self, reason: str) -> None:
        await self.hub.broadcast({"type": "state", "reason": reason, "payload": self.snapshot().model_dump(mode="json")})

    async def _wait_for_playback_signal(self, timeout: float) -> None:
        self._playback_signal.clear()
        try:
            await asyncio.wait_for(self._playback_signal.wait(), timeout=max(0.01, timeout))
        except TimeoutError:
            pass

    def _generation_stats(self) -> dict[str, float]:
        metrics = list(self.runtime.generation_metrics)
        if not metrics:
            return {
                "samples": 0.0,
                "ready_segments": float(len(self._ready_segments)),
                "buffered_seconds": self._ready_buffer_seconds(),
                "buffer_target": self._buffer_target_seconds,
                "prebuffer_min": self._initial_buffer_seconds,
            }
        keys = ["director", "host", "tts", "avatar", "total", "duration"]
        stats = {f"avg_{key}_seconds": sum(item.get(key, 0.0) for item in metrics) / len(metrics) for key in keys}
        stats["samples"] = float(len(metrics))
        stats["ready_segments"] = float(len(self._ready_segments))
        stats["buffered_seconds"] = self._ready_buffer_seconds()
        stats["buffer_target"] = self._buffer_target_seconds
        stats["prebuffer_min"] = self._initial_buffer_seconds
        return stats

    def _extract_voice_sample(self, request: VoiceCloneRequest, source_path: Path) -> Path:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError("ffmpeg is required to extract voice sample")
        sample_dir = DATA_DIR / "voice-samples"
        sample_dir.mkdir(parents=True, exist_ok=True)
        label = request.label.strip() or "voice"
        sample_path = sample_dir / f"{slugify(label)}-{int(request.start_seconds)}-{int(request.start_seconds + request.duration_seconds)}.wav"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{request.start_seconds:.3f}",
            "-t",
            f"{request.duration_seconds:.3f}",
            "-i",
            str(source_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-codec:a",
            "pcm_s16le",
            str(sample_path),
        ]
        completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
        if completed.returncode != 0 or not sample_path.is_file() or sample_path.stat().st_size <= 0:
            raise RuntimeError((completed.stderr or completed.stdout or "voice sample extraction failed")[-800:])
        return sample_path

    def _record_generation_metrics(self, metrics: dict[str, float]) -> None:
        self.runtime.generation_metrics.append(metrics)
        print(
            "segment timing "
            f"director={metrics.get('director', 0.0):.2f}s "
            f"host={metrics.get('host', 0.0):.2f}s "
            f"tts={metrics.get('tts', 0.0):.2f}s "
            f"avatar={metrics.get('avatar', 0.0):.2f}s "
            f"total={metrics.get('total', 0.0):.2f}s "
            f"duration={metrics.get('duration', 0.0):.2f}s",
            flush=True,
        )

    def _protected_media_names(self) -> set[str]:
        segments = [
            self.runtime.current_segment,
            self.runtime.latest_segment,
            *list(self._ready_segments),
        ]
        names: set[str] = set()
        for segment in segments:
            if segment is None:
                continue
            for url in (segment.audio_url, segment.avatar_video_url):
                if url:
                    names.add(url.rsplit("/", 1)[-1])
        return names

    def _cleanup_media_cache(self, protected_names: set[str]) -> None:
        now = time.time()
        cutoff = now - MEDIA_RETENTION_HOURS * 3600
        for directory in (self._audio_dir, AVATAR_VIDEO_DIR):
            directory.mkdir(parents=True, exist_ok=True)
            files = sorted(
                (path for path in directory.iterdir() if path.is_file()),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for index, path in enumerate(files):
                if path.name in protected_names:
                    continue
                try:
                    if index >= MEDIA_RETENTION_MAX_FILES or path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    continue

        work_root = AVATAR_VIDEO_DIR / "work"
        if work_root.is_dir():
            stale_work_cutoff = now - 600
            for path in work_root.iterdir():
                try:
                    if path.is_dir() and path.stat().st_mtime < stale_work_cutoff:
                        shutil.rmtree(path, ignore_errors=True)
                except OSError:
                    continue

    def _buffer_depth(self) -> int:
        return len(self._ready_segments)

    def _ready_buffer_seconds(self) -> float:
        return sum(max(0.0, float(segment.duration_seconds)) for segment in self._ready_segments)

    def _current_segment_position(self) -> float:
        segment = self.runtime.current_segment
        if segment is None:
            return 0.0
        position = self.runtime.current_segment_position_seconds
        started_at = self.runtime.current_segment_started_at
        if started_at is not None and not self.runtime.paused:
            position += max(0.0, time.monotonic() - started_at)
        return min(max(0.0, position), max(0.0, float(segment.duration_seconds)))

    def _accept_playback_client(self, client_id: str, *, claim: bool) -> bool:
        if not client_id:
            return False
        now = time.monotonic()
        current_id = self.runtime.playback_controller_id
        controller_stale = (
            not current_id
            or self.runtime.playback_controller_seen_at <= 0
            or now - self.runtime.playback_controller_seen_at > PLAYBACK_CONTROLLER_TIMEOUT_SECONDS
        )
        if current_id == client_id or (claim and controller_stale):
            self.runtime.playback_controller_id = client_id
            self.runtime.playback_controller_seen_at = now
            return True
        return False

    def _freeze_current_segment(self, request: PlaybackPauseRequest | None) -> None:
        segment = self.runtime.current_segment
        if segment is None:
            return
        position = self._current_segment_position()
        client_position_allowed = bool(
            request
            and (
                not request.client_id
                or self._accept_playback_client(request.client_id, claim=True)
            )
        )
        if request and client_position_allowed and request.timeline_epoch in {None, self.runtime.timeline_epoch}:
            if not request.segment_id or request.segment_id == segment.id:
                if request.position_seconds is not None:
                    position = min(max(0.0, request.position_seconds), max(0.0, segment.duration_seconds))
        self.runtime.current_segment_position_seconds = position
        self.runtime.current_segment_started_at = None

    async def _invalidate_timeline(self, reason: str) -> None:
        self._generation_epoch += 1
        self.runtime.timeline_epoch = self._generation_epoch
        self._segment_sequence = 0
        self._cancel_generation_tasks()
        self._avatar_renderer.abort()
        self._conversation.discard_pending()
        self._context_segment_orders.clear()
        self._next_generation_order = 1
        self._next_avatar_order = 1
        self._skipped_avatar_orders.clear()
        async with self._avatar_turn:
            self._avatar_turn.notify_all()
        self._ready_segments.clear()
        self._needs_prebuffer = True
        self.runtime.current_segment = None
        self.runtime.current_segment_position_seconds = 0.0
        self.runtime.current_segment_started_at = None
        self.runtime.product_elapsed_seconds = 0.0
        self.runtime.latest_segment = None
        self.runtime.last_host_line = ""
        self.runtime.last_subtitle = ""
        self.runtime.last_director_note = ""
        self.runtime.current_plan = None
        self.runtime.queue_depth = 0
        self.runtime.producer_state = "running"
        self.runtime.playback_controller_id = ""
        self.runtime.playback_controller_seen_at = 0.0
        await self.hub.broadcast(
            {
                "type": "timeline_reset",
                "payload": {"timeline_epoch": self.runtime.timeline_epoch, "reason": reason},
            }
        )

    def _update_queue_depth(self) -> None:
        self.runtime.queue_depth = self._buffer_depth()

    @staticmethod
    def _consume_task_result(task: asyncio.Task[LiveSegment | None]) -> None:
        try:
            task.result()
        except BaseException:
            pass

    def _cancel_generation_tasks(self) -> None:
        for task in self._generation_tasks.values():
            if not task.done():
                task.cancel()
                task.add_done_callback(self._consume_task_result)
        self._generation_tasks.clear()
        self._update_queue_depth()

    async def _await_segment_task(self, task: asyncio.Task[LiveSegment | None]) -> LiveSegment | None:
        while not self._stop.is_set():
            if task.done():
                try:
                    return await task
                except asyncio.CancelledError:
                    return None
            await asyncio.sleep(0.25)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return None

    async def _ensure_prefetching(self) -> None:
        if self._stop.is_set() or len(self.products) == 0:
            return
        running = len(self._generation_tasks)
        if self._ready_buffer_seconds() >= self._buffer_target_seconds or self._buffer_depth() >= self._max_ready_segments:
            if self.runtime.producer_state != "buffer_full":
                self.runtime.producer_state = "buffer_full"
                await self._emit_state("buffer_full")
            return
        if self.runtime.producer_state == "buffer_full":
            self.runtime.producer_state = "running"
        started = False
        while running < self._max_parallel_generations:
            if self._stop.is_set() or len(self.products) == 0:
                break
            buffered_or_inflight = self._ready_buffer_seconds() + running * self._estimated_segment_seconds
            if self._buffer_depth() + running >= self._max_ready_segments:
                break
            if buffered_or_inflight >= self._buffer_target_seconds:
                break
            generation_order = self._reserve_generation_order()
            self._generation_tasks[generation_order] = asyncio.create_task(
                self._generate_segment(publish=False, generation_order=generation_order)
            )
            running += 1
            started = True
        if started:
            self._update_queue_depth()
            await self._emit_state("prefetching")

    async def _harvest_prefetch(self, *, wait: bool = False) -> None:
        if not self._generation_tasks:
            return
        first_order = min(self._generation_tasks)
        first_task = self._generation_tasks[first_order]
        if wait and not first_task.done():
            await asyncio.wait({first_task}, timeout=0.5)
        while self._generation_tasks:
            generation_order = min(self._generation_tasks)
            task = self._generation_tasks[generation_order]
            if not task.done():
                break
            try:
                segment = task.result()
            except asyncio.CancelledError:
                segment = None
            except Exception as exc:
                segment = None
                await self.hub.broadcast({"type": "error", "payload": {"message": str(exc)}})
            self._generation_tasks.pop(generation_order, None)
            if segment is not None and segment.timeline_epoch == self.runtime.timeline_epoch:
                self._ready_segments.append(segment)
                await self.hub.broadcast({"type": "segment_ready", "payload": segment.model_dump(mode="json")})
        self._update_queue_depth()

    def _reserve_generation_order(self) -> int:
        generation_order = self._next_generation_order
        self._next_generation_order += 1
        return generation_order

    def _product_context(self, product: Product) -> str:
        return build_product_markdown(product)

    def _fast_host_script(
        self,
        product: Product,
        recent_comments: list[ViewerComment],
    ) -> HostScript:
        return HostScript(markdown=limit_spoken_text(fallback_host_text(product, recent_comments), 150))

    def _fast_director_plan(
        self,
        product: Product,
        recent_comments: list[ViewerComment],
    ) -> DirectorPlan:
        return DirectorPlan(markdown=fallback_director_markdown(product, recent_comments))

    async def _switch_product(self) -> None:
        self.runtime.current_product_index = (self.runtime.current_product_index + 1) % len(self.products)
        self.runtime.product_elapsed_seconds = 0.0
        self.runtime.recent_comments.clear()
        self._conversation.clear()
        self.runtime.last_director_note = ""
        self.runtime.last_host_line = ""
        self.runtime.last_subtitle = ""
        self.runtime.latest_segment = None
        self.runtime.current_plan = None
        self.runtime.next_audience_at = time.monotonic() + random.uniform(8, 18)

    async def _generate_segment(
        self,
        forced_text: str | None = None,
        *,
        publish: bool = True,
        generation_order: int | None = None,
    ) -> LiveSegment | None:
        order = generation_order if generation_order is not None else self._reserve_generation_order()
        reserved_epoch = self._generation_epoch
        draft: PlannedSegment | None = None
        context_segment_id = ""
        try:
            draft = await self._plan_segment(order, forced_text)
            audio_path = self._audio_dir / draft.audio_name
            step_started = time.monotonic()
            audio_path, duration, tts_provider = await self._stepfun.synthesize_tts(
                draft.spoken_text,
                audio_path,
                voice=self._voices.active_voice_value(),
            )
            draft.timings["tts"] = time.monotonic() - step_started
            if draft.generation_epoch != self._generation_epoch:
                return None

            if not await self._wait_for_avatar_order(draft.generation_epoch, draft.generation_order):
                return None
            step_started = time.monotonic()
            avatar_result = await asyncio.to_thread(
                self._avatar_renderer.render,
                audio_path,
                uuid.uuid4().hex,
                draft.spoken_text,
            )
            draft.timings["avatar"] = time.monotonic() - step_started
            if draft.generation_epoch != self._generation_epoch:
                return None

            media_duration = (
                float(avatar_result.duration_seconds)
                if avatar_result is not None and avatar_result.duration_seconds > 0
                else float(duration)
            )
            segment = LiveSegment(
                id=uuid.uuid4().hex,
                product_id=draft.product.id,
                speaker="host",
                subtitle=draft.subtitle,
                spoken_text=draft.spoken_text,
                audio_url=f"/api/audio/{draft.audio_name}" if audio_path else "",
                duration_seconds=media_duration,
                created_at=utcnow(),
                gesture="",
                energy="",
                director_note=limit_spoken_text(draft.director_plan.markdown, 80),
                tts_provider=tts_provider,
                avatar_video_url=avatar_result.video_url if avatar_result else "",
                avatar_backend=avatar_result.backend if avatar_result else "",
                timeline_epoch=draft.generation_epoch,
                sequence=0,
            )
            self._context_segment_orders[segment.id] = draft.generation_order
            context_segment_id = segment.id
            self._record_generation_metrics(
                {
                    **draft.timings,
                    "total": time.monotonic() - draft.started_at,
                    "duration": media_duration,
                }
            )
            self._generated_since_cleanup += 1
            if self._generated_since_cleanup >= 12:
                self._generated_since_cleanup = 0
                protected_names = self._protected_media_names()
                asyncio.create_task(
                    asyncio.to_thread(self._cleanup_media_cache, protected_names)
                )
            if publish:
                published = await self._publish_segment(segment)
                if published is not None:
                    segment = published
            return segment
        finally:
            if draft is not None:
                if not context_segment_id:
                    self._conversation.discard_turn(draft.generation_order)
            await asyncio.shield(
                self._finish_avatar_order(
                    draft.generation_epoch if draft is not None else reserved_epoch,
                    order,
                )
            )

    async def _plan_segment(self, generation_order: int, forced_text: str | None) -> PlannedSegment:
        async with self._planning_lock:
            started_at = time.monotonic()
            timings = {"director": 0.0, "host": 0.0, "tts": 0.0, "avatar": 0.0}
            generation_epoch = self._generation_epoch
            product = self.current_product
            elapsed_seconds = self.runtime.product_elapsed_seconds + self._current_segment_position()
            buffered_or_planned = self._ready_buffer_seconds() + len(self._generation_tasks) * self._estimated_segment_seconds
            use_fast_path = forced_text is None and buffered_or_planned < self._initial_buffer_seconds
            product_markdown = self._product_context(product)
            reserved_comments = False
            staged_context = False
            try:
                if forced_text is None:
                    if time.monotonic() >= self.runtime.next_audience_at:
                        audience_line = ""
                        if self._audience.should_generate():
                            audience_prompt = build_audience_user_prompt(
                                elapsed_seconds=elapsed_seconds,
                            )
                            audience_line = await self._stepfun.run_audience(
                                audience_prompt,
                                product_markdown=product_markdown,
                            )
                            if not audience_line:
                                audience_line = fallback_audience_comment(product)
                        if audience_line:
                            comment = ViewerComment(
                                id=uuid.uuid4().hex,
                                user="热心观众",
                                text=audience_line,
                                created_at=utcnow(),
                            )
                            self.runtime.recent_comments.append(comment)
                            self._conversation.add_comment(comment)
                            self.runtime.comment_count += 1
                            await self.hub.broadcast(
                                {"type": "comment", "payload": comment.model_dump(mode="json")}
                            )
                        self.runtime.next_audience_at = time.monotonic() + random.uniform(
                            AUDIENCE_MIN_INTERVAL, AUDIENCE_MAX_INTERVAL
                        )

                comments = self._conversation.reserve_comments(generation_order) if forced_text is None else ()
                reserved_comments = forced_text is None
                if forced_text is not None:
                    director_prompt = "# 管理员强制播报\n\n请直接播报管理员指定台词。"
                    director_plan = DirectorPlan(markdown="按管理员强制播报。")
                    host_prompt = f"# 管理员强制播报\n\n{forced_text}"
                    host_script = HostScript(markdown=forced_text)
                elif use_fast_path:
                    director_prompt = build_director_user_prompt(
                        comments=format_comments(comments),
                        elapsed_seconds=elapsed_seconds,
                        talk_minutes=product.talk_minutes,
                    )
                    director_plan = self._fast_director_plan(product, list(comments))
                    host_prompt = build_host_user_prompt(
                        comments=format_comments(comments),
                        director_markdown=director_plan.markdown,
                        elapsed_seconds=elapsed_seconds,
                        talk_minutes=product.talk_minutes,
                    )
                    host_script = self._fast_host_script(product, list(comments))
                else:
                    director_prompt = build_director_user_prompt(
                        comments=format_comments(comments),
                        elapsed_seconds=elapsed_seconds,
                        talk_minutes=product.talk_minutes,
                    )
                    step_started = time.monotonic()
                    director_plan = await self._stepfun.run_director(
                        director_prompt,
                        product_markdown=product_markdown,
                        history=self._conversation.director_history(),
                    )
                    timings["director"] = time.monotonic() - step_started

                    host_prompt = build_host_user_prompt(
                        comments=format_comments(comments),
                        director_markdown=director_plan.markdown,
                        elapsed_seconds=elapsed_seconds,
                        talk_minutes=product.talk_minutes,
                    )
                    step_started = time.monotonic()
                    host_script = await self._stepfun.run_host(
                        host_prompt,
                        product_markdown=product_markdown,
                        history=self._conversation.host_history(),
                    )
                    timings["host"] = time.monotonic() - step_started

                self.runtime.current_plan = director_plan
                spoken_text = limit_spoken_text(host_script.markdown)
                if not spoken_text:
                    fallback_comments = list(comments)
                    spoken_text = limit_spoken_text(self._fast_host_script(product, fallback_comments).markdown)
                subtitle = spoken_text
                self._conversation.stage_turn(
                    generation_order,
                    director_input=director_prompt,
                    director_markdown=director_plan.markdown,
                    host_input=host_prompt,
                    host_text=spoken_text,
                )
                staged_context = True
                return PlannedSegment(
                    generation_order=generation_order,
                    generation_epoch=generation_epoch,
                    product=product,
                    director_plan=director_plan,
                    host_script=host_script,
                    spoken_text=spoken_text,
                    subtitle=subtitle,
                    audio_name=f"{ts()}-{uuid.uuid4().hex[:8]}.mp3",
                    started_at=started_at,
                    timings=timings,
                    forced=forced_text is not None,
                )
            finally:
                if reserved_comments and not staged_context:
                    self._conversation.discard_turn(generation_order)

    async def _wait_for_avatar_order(self, generation_epoch: int, generation_order: int) -> bool:
        async with self._avatar_turn:
            await self._avatar_turn.wait_for(
                lambda: generation_epoch != self._generation_epoch
                or generation_order == self._next_avatar_order
            )
            return generation_epoch == self._generation_epoch

    async def _finish_avatar_order(self, generation_epoch: int, generation_order: int) -> None:
        async with self._avatar_turn:
            if generation_epoch != self._generation_epoch:
                return
            self._skipped_avatar_orders.add(generation_order)
            while self._next_avatar_order in self._skipped_avatar_orders:
                self._skipped_avatar_orders.remove(self._next_avatar_order)
                self._next_avatar_order += 1
            self._avatar_turn.notify_all()

    async def _publish_segment(self, segment: LiveSegment) -> LiveSegment | None:
        if segment.timeline_epoch != self.runtime.timeline_epoch or self.runtime.paused:
            self._discard_segment_context(segment)
            return None
        self._segment_sequence += 1
        segment = segment.model_copy(update={"sequence": self._segment_sequence})
        self._commit_segment_context(segment)
        self.runtime.current_segment = segment
        self.runtime.current_segment_position_seconds = 0.0
        self.runtime.current_segment_started_at = time.monotonic()
        self.runtime.latest_segment = segment
        self.runtime.last_host_line = segment.spoken_text
        self.runtime.last_subtitle = segment.subtitle
        self.runtime.last_segment_at = time.monotonic()
        self._update_queue_depth()
        self.runtime.last_director_note = segment.director_note
        await self.hub.broadcast({"type": "segment", "payload": segment.model_dump(mode="json")})
        await self._emit_state("segment")
        return segment

    def _commit_segment_context(self, segment: LiveSegment) -> None:
        generation_order = self._context_segment_orders.pop(segment.id, None)
        if generation_order is not None:
            self._conversation.commit_turn(generation_order)

    def _discard_segment_context(self, segment: LiveSegment) -> None:
        generation_order = self._context_segment_orders.pop(segment.id, None)
        if generation_order is not None:
            self._conversation.discard_turn(generation_order)

    async def _complete_current_segment(self) -> None:
        segment = self.runtime.current_segment
        if segment is None:
            return
        self.runtime.product_elapsed_seconds += max(0.0, float(segment.duration_seconds))
        self.runtime.current_segment = None
        self.runtime.current_segment_position_seconds = 0.0
        self.runtime.current_segment_started_at = None
        product_duration = max(1, self.current_product.talk_minutes) * 60
        if self.runtime.product_elapsed_seconds >= product_duration and self.products:
            await self._invalidate_timeline("product_finished")
            await self._switch_product()
            await self._emit_state("product_finished")

    async def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.runtime.running or len(self.products) == 0:
                    self._cancel_generation_tasks()
                    self._avatar_renderer.abort()
                    self._update_queue_depth()
                    await asyncio.sleep(0.5)
                    continue

                await self._harvest_prefetch(wait=False)
                await self._ensure_prefetching()

                if self.runtime.paused:
                    # Pause freezes playout but allows the bounded producer buffer to fill.
                    await self._wait_for_playback_signal(0.25)
                    continue

                if self.runtime.current_segment is not None:
                    position = self._current_segment_position()
                    if position >= max(0.1, float(self.runtime.current_segment.duration_seconds)):
                        await self._complete_current_segment()
                        continue
                    await self._wait_for_playback_signal(
                        min(0.25, max(0.05, float(self.runtime.current_segment.duration_seconds) - position))
                    )
                    continue

                if not self._ready_segments:
                    await self._harvest_prefetch(wait=True)
                    await self._ensure_prefetching()
                    await asyncio.sleep(0.25)
                    continue

                if self._needs_prebuffer and self._ready_buffer_seconds() < self._initial_buffer_seconds:
                    await self._harvest_prefetch(wait=True)
                    await self._ensure_prefetching()
                    await asyncio.sleep(0.25)
                    continue

                segment = self._ready_segments.popleft()
                self._needs_prebuffer = False
                self._update_queue_depth()
                await self._publish_segment(segment)
                await self._ensure_prefetching()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.hub.broadcast({"type": "error", "payload": {"message": str(exc)}})
                await asyncio.sleep(2.0)

    async def rebuild_products(self, products: list[Product]) -> None:
        await self.set_products(products)

    async def force_next_turn(self, text: str | None = None) -> LiveSegment:
        async with self._lock:
            segment = await self._generate_segment(forced_text=text, publish=False)
            if segment is None:
                raise RuntimeError("强制播报生成已失效")
            self._ready_segments.appendleft(segment)
            self._update_queue_depth()
            await self.hub.broadcast({"type": "segment_ready", "payload": segment.model_dump(mode="json")})
            await self._emit_state("forced_segment_queued")
            return segment
