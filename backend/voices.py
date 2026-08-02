from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from backend.config import STEPFUN_TTS_MODEL, STEPFUN_TTS_VOICE, VOICES_FILE
from backend.schemas import VoiceListResponse, VoiceProfile


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fa5]+", "-", value.strip()).strip("-").lower()
    return slug or "voice"


class VoiceStore:
    def __init__(self) -> None:
        self.path = VOICES_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._voices: list[VoiceProfile] = []
        self._active_voice_id = "default"
        self._load()
        self._ensure_default()
        self._save()

    def list_response(self) -> VoiceListResponse:
        return VoiceListResponse(
            active_voice_id=self._active_voice_id,
            active_voice=self.active_voice(),
            voices=list(self._voices),
        )

    def active_voice(self) -> VoiceProfile | None:
        return self.get(self._active_voice_id) or (self._voices[0] if self._voices else None)

    def active_voice_value(self) -> str:
        return (self.active_voice().voice if self.active_voice() else STEPFUN_TTS_VOICE) or STEPFUN_TTS_VOICE

    def get(self, voice_id: str) -> VoiceProfile | None:
        voice_id = voice_id.strip()
        for voice in self._voices:
            if voice.id == voice_id:
                return voice
        return None

    def set_active(self, voice_id: str) -> VoiceProfile:
        voice = self.get(voice_id)
        if voice is None:
            raise KeyError(voice_id)
        self._active_voice_id = voice.id
        self._save()
        return voice

    def upsert_cloned(
        self,
        *,
        label: str,
        voice: str,
        model: str,
        source_path: str,
        sample_path: str,
        transcript: str,
    ) -> VoiceProfile:
        normalized_label = label.strip() or "自定义音色"
        existing = next((item for item in self._voices if item.label == normalized_label and item.cloned), None)
        profile = VoiceProfile(
            id=existing.id if existing else self._unique_id(slugify(normalized_label)),
            label=normalized_label,
            voice=voice,
            model=model,
            source_path=source_path,
            sample_path=sample_path,
            transcript=transcript,
            cloned=True,
            system=False,
            created_at=utcnow(),
        )
        if existing:
            index = self._voices.index(existing)
            self._voices[index] = profile
        else:
            self._voices.append(profile)
        self._active_voice_id = profile.id
        self._save()
        return profile

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            self._active_voice_id = str(payload.get("active_voice_id") or "default")
            self._voices = [VoiceProfile.model_validate(item) for item in payload.get("voices", [])]
        except Exception:
            self._voices = []
            self._active_voice_id = "default"

    def _save(self) -> None:
        payload = {
            "active_voice_id": self._active_voice_id,
            "voices": [voice.model_dump(mode="json") for voice in self._voices],
        }
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _ensure_default(self) -> None:
        existing = self.get("default")
        default = VoiceProfile(
            id="default",
            label="默认音色",
            voice=STEPFUN_TTS_VOICE,
            model=STEPFUN_TTS_MODEL,
            system=True,
            cloned=False,
            created_at=existing.created_at if existing else utcnow(),
        )
        if existing:
            index = self._voices.index(existing)
            self._voices[index] = default
        else:
            self._voices.insert(0, default)
        if self.get(self._active_voice_id) is None:
            self._active_voice_id = "default"

    def _unique_id(self, base: str) -> str:
        existing = {voice.id for voice in self._voices}
        if base not in existing:
            return base
        index = 2
        while f"{base}-{index}" in existing:
            index += 1
        return f"{base}-{index}"
