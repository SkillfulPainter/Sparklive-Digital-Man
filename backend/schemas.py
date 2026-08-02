from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class PriceTier(BaseModel):
    name: str
    badge: str
    credits: str
    notes: list[str] = Field(default_factory=list)


class Product(BaseModel):
    id: str
    name: str
    category: str
    summary: str
    detail: str
    highlights: list[str] = Field(default_factory=list)
    use_cases: list[str] = Field(default_factory=list)
    audience: list[str] = Field(default_factory=list)
    price_tiers: list[PriceTier] = Field(default_factory=list)
    cta: str = ""
    talk_minutes: int = 15
    talk_style: str = ""


class ViewerComment(BaseModel):
    id: str
    user: str
    text: str
    created_at: datetime


class DirectorPlan(BaseModel):
    markdown: str


class HostScript(BaseModel):
    markdown: str


class LiveSegment(BaseModel):
    id: str
    product_id: str
    speaker: Literal["host"]
    subtitle: str
    spoken_text: str
    audio_url: str = ""
    duration_seconds: float
    created_at: datetime
    gesture: str = ""
    energy: str = ""
    director_note: str = ""
    tts_provider: str = "stepfun"
    avatar_video_url: str = ""
    avatar_backend: str = ""
    timeline_epoch: int = 0
    sequence: int = 0


class LiveStateSnapshot(BaseModel):
    running: bool
    paused: bool
    current_product_id: str
    current_product_name: str
    product_index: int
    product_elapsed_seconds: float
    product_remaining_seconds: float
    viewer_count: int
    comment_count: int
    last_director_note: str = ""
    last_host_line: str = ""
    last_subtitle: str = ""
    next_audience_in_seconds: float = 0.0
    latest_segment: LiveSegment | None = None
    queue_depth: int = 0
    generation_stats: dict[str, float] = Field(default_factory=dict)
    recent_comments: list[ViewerComment] = Field(default_factory=list)
    current_plan: DirectorPlan | None = None
    timeline_epoch: int = 0
    playback_state: Literal["playing", "paused"] = "playing"
    producer_state: Literal["running", "buffer_full", "stopped"] = "running"
    buffered_seconds: float = 0.0
    buffer_target_seconds: float = 0.0
    current_segment_id: str = ""
    current_segment_position_seconds: float = 0.0
    upcoming_segments: list[LiveSegment] = Field(default_factory=list)
    playback_controlled: bool = False


class SaveProductsRequest(BaseModel):
    products: list[Product]


class CommentCreateRequest(BaseModel):
    user: str = "观众"
    text: str


class DebugSpeakRequest(BaseModel):
    mode: Literal["host", "director"] = "host"
    text: str | None = None


class AvatarBackendSwitchRequest(BaseModel):
    backend: Literal["auto", "flashhead", "musetalk", "live2d", "mock"]


class VoiceProfile(BaseModel):
    id: str
    label: str
    voice: str
    model: str = ""
    source_path: str = ""
    sample_path: str = ""
    transcript: str = ""
    cloned: bool = False
    system: bool = False
    created_at: datetime


class VoiceListResponse(BaseModel):
    active_voice_id: str
    active_voice: VoiceProfile | None = None
    voices: list[VoiceProfile] = Field(default_factory=list)


class VoiceSwitchRequest(BaseModel):
    voice_id: str


class VoiceCloneRequest(BaseModel):
    label: str
    source_path: str
    start_seconds: float = Field(default=0.0, ge=0)
    duration_seconds: float = Field(default=10.0, ge=1, le=30)
    text: str = ""
    model: str = ""


class ControlResponse(BaseModel):
    ok: bool
    message: str


class PlaybackPauseRequest(BaseModel):
    segment_id: str = ""
    position_seconds: float | None = Field(default=None, ge=0)
    timeline_epoch: int | None = None
    client_id: str = ""


class PlaybackEventRequest(BaseModel):
    event: Literal["started", "position", "ended"]
    segment_id: str
    timeline_epoch: int
    client_id: str
    position_seconds: float = Field(default=0.0, ge=0)

