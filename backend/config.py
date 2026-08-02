from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
DATA_DIR = ROOT / "data"
RUNTIME_DIR = ROOT / "runtime"
AUDIO_DIR = RUNTIME_DIR / "audio"
FRONTEND_DIST = ROOT / "frontend" / "dist"
PRODUCTS_FILE = DATA_DIR / "products.json"
VOICES_FILE = DATA_DIR / "voices.json"

STEPFUN_API_KEY = os.getenv("STEPFUN_API_KEY", "").strip()
STEPFUN_BASE_URL = os.getenv("STEPFUN_BASE_URL", "https://api.stepfun.com/step_plan/v1").strip()
STEPFUN_CHAT_MODEL = os.getenv("STEPFUN_CHAT_MODEL", "step-3.7-flash").strip()
STEPFUN_DIRECTOR_MODEL = os.getenv("STEPFUN_DIRECTOR_MODEL", "step-3.5-flash").strip()
STEPFUN_HOST_MODEL = os.getenv("STEPFUN_HOST_MODEL", "step-3.5-flash").strip()
STEPFUN_TTS_MODEL = os.getenv("STEPFUN_TTS_MODEL", "stepaudio-2.5-tts").strip()
STEPFUN_TTS_VOICE = os.getenv("STEPFUN_TTS_VOICE", "cixingnansheng").strip()

PRODUCT_DURATION_MINUTES = int(os.getenv("PRODUCT_DURATION_MINUTES", "15"))
AUDIENCE_MIN_INTERVAL = float(os.getenv("AUDIENCE_MIN_INTERVAL", "18"))
AUDIENCE_MAX_INTERVAL = float(os.getenv("AUDIENCE_MAX_INTERVAL", "42"))
LIVE_BUFFER_TARGET_SECONDS = float(os.getenv("LIVE_BUFFER_TARGET_SECONDS", "45"))
LIVE_INITIAL_BUFFER_SECONDS = float(os.getenv("LIVE_INITIAL_BUFFER_SECONDS", "14"))
PLAYBACK_CONTROLLER_TIMEOUT_SECONDS = float(os.getenv("PLAYBACK_CONTROLLER_TIMEOUT_SECONDS", "30"))
LIVE_MAX_PARALLEL_GENERATIONS = max(1, int(os.getenv("LIVE_MAX_PARALLEL_GENERATIONS", "3")))
LIVE_ESTIMATED_SEGMENT_SECONDS = max(5.0, float(os.getenv("LIVE_ESTIMATED_SEGMENT_SECONDS", "15")))
MEDIA_RETENTION_MAX_FILES = max(20, int(os.getenv("MEDIA_RETENTION_MAX_FILES", "180")))
MEDIA_RETENTION_HOURS = max(1.0, float(os.getenv("MEDIA_RETENTION_HOURS", "48")))
DEFAULT_PORT = int(os.getenv("PORT", "8000"))

AVATAR_RENDERING_ENABLED = os.getenv("AVATAR_RENDERING_ENABLED", "1").strip() not in {"0", "false", "False"}
AVATAR_BACKEND = os.getenv("AVATAR_BACKEND", "auto").strip()
AVATAR_RENDER_TIMEOUT_SECONDS = float(os.getenv("AVATAR_RENDER_TIMEOUT_SECONDS", "300"))
AVATAR_FLASHHEAD_SAMPLE_STEPS = max(2, min(4, int(os.getenv("AVATAR_FLASHHEAD_SAMPLE_STEPS", "2"))))
SPARKLIVE_STUDIO_ROOT = Path(
    os.getenv("SPARKLIVE_STUDIO_ROOT", str(ROOT.parent / "SparkLive-Studio"))
).resolve()
AVATAR_PORTRAIT_IMAGE = os.getenv("AVATAR_PORTRAIT_IMAGE", "").strip()
