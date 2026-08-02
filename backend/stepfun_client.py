from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from typing import Any, Sequence

import httpx
from openai import AsyncOpenAI
from mutagen.mp3 import MP3

from backend.config import (
    AUDIO_DIR,
    STEPFUN_API_KEY,
    STEPFUN_BASE_URL,
    STEPFUN_CHAT_MODEL,
    STEPFUN_DIRECTOR_MODEL,
    STEPFUN_HOST_MODEL,
    STEPFUN_TTS_MODEL,
    STEPFUN_TTS_VOICE,
)
from backend.conversation import ChatMessage
from backend.prompts import (
    AUDIENCE_SYSTEM_PROMPT,
    DIRECTOR_SYSTEM_PROMPT,
    HOST_SYSTEM_PROMPT,
    fallback_director_from_prompt,
    fallback_host_from_prompt,
)
from backend.schemas import DirectorPlan, HostScript


def estimate_speech_seconds(text: str) -> float:
    return max(5.0, min(24.0, len(text) / 5.2))


def audio_duration(path: Path, fallback_text: str) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        try:
            value = float(result.stdout.strip())
            if value > 0:
                return value
        except ValueError:
            pass
    try:
        value = float(MP3(str(path)).info.length)
        if value > 0:
            return value
    except Exception:
        pass
    return estimate_speech_seconds(fallback_text)


def standard_api_base_url() -> str:
    base_url = STEPFUN_BASE_URL.rstrip("/")
    return base_url.replace("/step_plan/v1", "/v1")


def voice_clone_base_urls() -> list[str]:
    configured = STEPFUN_BASE_URL.rstrip("/")
    standard = standard_api_base_url()
    return list(dict.fromkeys([configured, standard]))


def _response_error_message(action: str, response: httpx.Response) -> str:
    detail = response.text.strip()
    if len(detail) > 500:
        detail = detail[:500].rstrip() + "..."
    return f"{action} failed: HTTP {response.status_code} {detail or response.reason_phrase}"


class StepFunClient:
    def __init__(self) -> None:
        if not STEPFUN_API_KEY:
            raise RuntimeError("STEPFUN_API_KEY is missing from .env")
        self._client = AsyncOpenAI(api_key=STEPFUN_API_KEY, base_url=STEPFUN_BASE_URL)
        self._http = httpx.AsyncClient(
            base_url=STEPFUN_BASE_URL,
            headers={"Authorization": f"Bearer {STEPFUN_API_KEY}", "Content-Type": "application/json"},
            timeout=httpx.Timeout(90.0),
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def run_director(
        self,
        prompt: str,
        *,
        product_markdown: str = "",
        history: Sequence[ChatMessage] = (),
    ) -> DirectorPlan:
        try:
            text = await self._run_chat(
                model=STEPFUN_DIRECTOR_MODEL,
                system_prompt=DIRECTOR_SYSTEM_PROMPT,
                user_prompt=prompt,
                product_markdown=product_markdown,
                history=history,
                temperature=0.7,
                top_p=0.9,
            )
            return DirectorPlan(markdown=text)
        except Exception:
            return self._fallback_director(prompt, product_markdown)

    async def run_host(
        self,
        prompt: str,
        *,
        product_markdown: str = "",
        history: Sequence[ChatMessage] = (),
    ) -> HostScript:
        try:
            text = await self._run_chat(
                model=STEPFUN_HOST_MODEL,
                system_prompt=HOST_SYSTEM_PROMPT,
                user_prompt=prompt,
                product_markdown=product_markdown,
                history=history,
                temperature=0.9,
                top_p=0.95,
            )
            return HostScript(markdown=text)
        except Exception:
            return self._fallback_host(prompt, product_markdown)

    async def run_audience(self, prompt: str, *, product_markdown: str = "") -> str:
        try:
            return await self._run_chat(
                model=STEPFUN_CHAT_MODEL,
                system_prompt=AUDIENCE_SYSTEM_PROMPT,
                user_prompt=prompt,
                product_markdown=product_markdown,
                temperature=0.8,
                top_p=0.95,
                max_tokens=120,
            )
        except Exception:
            return ""

    async def _run_chat(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        top_p: float,
        product_markdown: str = "",
        history: Sequence[ChatMessage] = (),
        max_tokens: int = 900,
    ) -> str:
        response = await asyncio.wait_for(
            self._client.chat.completions.create(
                model=model,
                messages=self._build_messages(
                    product_markdown=product_markdown,
                    history=history,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                ),
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
            ),
            timeout=22,
        )
        text = (response.choices[0].message.content or "").strip()
        if not text:
            raise RuntimeError("empty model response")
        return text

    async def clone_voice(self, sample_path: Path, *, label: str, model: str, text: str = "") -> str:
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {STEPFUN_API_KEY}"},
            timeout=httpx.Timeout(90.0),
        ) as upload_client:
            with sample_path.open("rb") as sample_file:
                upload_response = await upload_client.post(
                    f"{standard_api_base_url()}/files",
                    data={"purpose": "storage"},
                    files={"file": (sample_path.name, sample_file, self._audio_mime_type(sample_path))},
                )
        if upload_response.status_code >= 400:
            raise RuntimeError(_response_error_message("voice sample upload", upload_response))
        file_id = str(upload_response.json().get("id") or "").strip()
        if not file_id:
            raise RuntimeError(f"voice sample upload returned no file id for {label}")
        payload: dict[str, str] = {
            "file_id": file_id,
            "model": model or STEPFUN_TTS_MODEL,
        }
        if text.strip():
            payload["text"] = text.strip()
        response_payload: dict[str, Any] | None = None
        last_error = ""
        for base_url in voice_clone_base_urls():
            async with httpx.AsyncClient(
                headers={"Authorization": f"Bearer {STEPFUN_API_KEY}", "Content-Type": "application/json"},
                timeout=httpx.Timeout(90.0),
            ) as create_client:
                response = await create_client.post(f"{base_url}/audio/voices", json=payload)
            if response.status_code < 400:
                response_payload = response.json()
                break
            last_error = _response_error_message("voice clone", response)
            if response.status_code not in {404, 405}:
                break
        if response_payload is None:
            raise RuntimeError(last_error or f"voice clone failed for {label}")
        voice_id = str(response_payload.get("id") or "").strip()
        if not voice_id:
            raise RuntimeError(f"voice clone returned no id for {label}")
        return voice_id

    @staticmethod
    def _audio_mime_type(path: Path) -> str:
        if path.suffix.lower() == ".wav":
            return "audio/wav"
        return "audio/mpeg"

    async def synthesize_tts(
        self,
        text: str,
        output_path: Path | None = None,
        *,
        voice: str | None = None,
    ) -> tuple[Path | None, float, str]:
        output_path = output_path or AUDIO_DIR / "speech.mp3"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        selected_voice = (voice or STEPFUN_TTS_VOICE).strip() or STEPFUN_TTS_VOICE
        try:
            response = await self._http.post(
                "/audio/speech",
                json={
                    "model": STEPFUN_TTS_MODEL,
                    "input": text,
                    "voice": selected_voice,
                    "response_format": "mp3",
                },
            )
            if response.status_code >= 400:
                fallback = await self._http.post(
                    "/audio/speech",
                    json={
                        "model": "step-tts-2",
                        "input": text,
                        "voice": selected_voice,
                        "response_format": "mp3",
                    },
                )
                fallback.raise_for_status()
                audio_bytes = fallback.content
            else:
                audio_bytes = response.content
            output_path.write_bytes(audio_bytes)
            duration = audio_duration(output_path, text)
            return output_path, float(duration), "stepfun"
        except Exception:
            estimated = estimate_speech_seconds(text)
            return None, float(estimated), "browser"

    @staticmethod
    def _build_messages(
        *,
        product_markdown: str,
        history: Sequence[ChatMessage],
        system_prompt: str,
        user_prompt: str,
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
        ]
        if product_markdown.strip():
            messages.append(
                {
                    "role": "user",
                    "content": f"# 当前商品信息\n\n{product_markdown.strip()}",
                }
            )
        messages.extend({"role": item["role"], "content": item["content"]} for item in history)
        messages.append({"role": "user", "content": user_prompt})
        return messages

    def _fallback_director(self, prompt: str, product_markdown: str = "") -> DirectorPlan:
        source = f"{product_markdown}\n\n{prompt}" if product_markdown else prompt
        return DirectorPlan(markdown=fallback_director_from_prompt(source))

    def _fallback_host(self, prompt: str, product_markdown: str = "") -> HostScript:
        source = f"{product_markdown}\n\n{prompt}" if product_markdown else prompt
        return HostScript(markdown=fallback_host_from_prompt(source))
