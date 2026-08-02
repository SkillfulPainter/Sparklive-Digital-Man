from __future__ import annotations

import json
import os
import select
import shutil
import struct
import subprocess
import threading
import time
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path

from backend.config import (
    AVATAR_BACKEND,
    AVATAR_FLASHHEAD_SAMPLE_STEPS,
    AVATAR_PORTRAIT_IMAGE,
    AVATAR_RENDER_TIMEOUT_SECONDS,
    AVATAR_RENDERING_ENABLED,
    ROOT,
    RUNTIME_DIR,
    SPARKLIVE_STUDIO_ROOT,
)


AVATAR_VIDEO_DIR = RUNTIME_DIR / "avatar-videos"
AVATAR_ASSET_DIR = RUNTIME_DIR / "avatar-assets"
LIVE2D_MODEL_DIR = ROOT / "frontend" / "public" / "models" / "Mao"
LIVE2D_CORE_SCRIPT = ROOT / "frontend" / "public" / "cubism" / "core" / "live2dcubismcore.min.js"


@dataclass(frozen=True)
class AvatarRenderResult:
    backend: str
    video_url: str
    video_path: Path | None
    duration_seconds: float
    frame_count: int


class AvatarRenderer:
    def __init__(self) -> None:
        self.enabled = AVATAR_RENDERING_ENABLED
        self.backend = AVATAR_BACKEND
        self.studio_root = SPARKLIVE_STUDIO_ROOT
        self.studio_python = self.studio_root / "Software" / "python-venv" / "bin" / "python"
        self.studio_src = self.studio_root / "src"
        self.browser_ffmpeg = self._find_browser_ffmpeg()
        self.output_dir = AVATAR_VIDEO_DIR
        self.asset_dir = AVATAR_ASSET_DIR
        self.portrait_image = Path(AVATAR_PORTRAIT_IMAGE).expanduser() if AVATAR_PORTRAIT_IMAGE else self.asset_dir / "default_portrait.png"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self._workers: dict[str, subprocess.Popen[str]] = {}
        self._worker_lock = threading.Lock()
        self._render_lock = threading.Lock()
        self._ensure_default_portrait()

    def render(self, audio_path: Path | None, segment_id: str, text: str) -> AvatarRenderResult | None:
        with self._render_lock:
            if not self.enabled or audio_path is None or not audio_path.is_file():
                return None
            backends = self._backend_candidates()
            needs_studio = any(backend not in {"live2d", "mock"} for backend in backends)
            if needs_studio and (not self.studio_python.is_file() or not self.studio_src.is_dir()):
                return None
            last_error: str | None = None
            for backend in backends:
                try:
                    return self._render_with_backend(backend, audio_path, segment_id)
                except Exception as exc:
                    last_error = str(exc)
                    continue
            if last_error:
                print(f"avatar render failed for {segment_id}: {last_error}", flush=True)
            return None

    def selected_backend_label(self) -> str:
        candidates = self._backend_candidates()
        return candidates[0] if candidates else "disabled"

    def set_backend(self, backend: str) -> None:
        self.backend = backend.strip().lower() or "auto"

    def close(self) -> None:
        with self._worker_lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for process in workers:
            if process.poll() is None:
                try:
                    if process.stdin:
                        process.stdin.write("__quit__\n")
                        process.stdin.flush()
                except Exception:
                    pass
                process.terminate()

    def abort(self) -> None:
        with self._worker_lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for process in workers:
            if process.poll() is None:
                process.kill()

    def status(self) -> dict[str, object]:
        flashhead_required = self._flashhead_required_files()
        musetalk_required = self._musetalk_required_files()
        live2d_required = self._live2d_required_files()
        return {
            "enabled": self.enabled,
            "configured_backend": self.backend,
            "selected_backend": self.selected_backend_label(),
            "backend_candidates": self._backend_candidates(),
            "studio_root": str(self.studio_root),
            "studio_python_ready": self.studio_python.is_file(),
            "studio_src_ready": self.studio_src.is_dir(),
            "portrait_image": str(self.portrait_image),
            "portrait_ready": self.portrait_image.is_file(),
            "flashhead_ready": all(path.is_file() for path in flashhead_required),
            "flashhead_missing": [str(path) for path in flashhead_required if not path.is_file()],
            "musetalk_ready": all(path.is_file() for path in musetalk_required),
            "musetalk_missing": [str(path) for path in musetalk_required if not path.is_file()],
            "live2d_ready": all(path.is_file() for path in live2d_required),
            "live2d_missing": [str(path) for path in live2d_required if not path.is_file()],
            "flashhead_sample_steps": AVATAR_FLASHHEAD_SAMPLE_STEPS,
            "browser_video_ready": self.browser_ffmpeg is not None,
        }

    def _backend_candidates(self) -> list[str]:
        value = self.backend.lower()
        if value in {"mock", "musetalk", "flashhead", "live2d"}:
            if value == "live2d":
                return ["live2d"]
            if value == "mock":
                return ["mock"]
            if value == "flashhead" and not self._flashhead_ready():
                return ["live2d"]
            if value == "musetalk" and not self._musetalk_ready():
                return ["live2d"]
            return [value, "live2d"]
        candidates: list[str] = []
        if self._flashhead_ready():
            candidates.append("flashhead")
        if self._musetalk_ready():
            candidates.append("musetalk")
        candidates.append("live2d")
        return candidates

    def _render_with_backend(self, backend: str, audio_path: Path, segment_id: str) -> AvatarRenderResult:
        if backend == "live2d":
            return AvatarRenderResult(
                backend="live2d",
                video_url="",
                video_path=None,
                duration_seconds=0.0,
                frame_count=0,
            )
        run_id = f"{segment_id}-{backend}-{uuid.uuid4().hex[:8]}"
        work_dir = self.output_dir / "work" / run_id
        try:
            if backend in {"flashhead", "musetalk"}:
                payload = self._render_with_worker(backend, audio_path, segment_id, work_dir)
                return self._result_from_payload(payload, backend, segment_id)

            command = [
                str(self.studio_python),
                "-m",
                "sparklive.avatar_streaming.service",
                "--backend",
                backend,
                "--portrait",
                str(self.portrait_image),
                "--audio",
                str(audio_path),
                "--output-dir",
                str(work_dir),
                "--fps",
                "25",
                "--width",
                "512",
                "--height",
                "512",
                "--max-duration",
                "30",
            ]
            env = os.environ.copy()
            env["PYTHONPATH"] = f"{self.studio_src}{os.pathsep}{env.get('PYTHONPATH', '')}"
            completed = subprocess.run(
                command,
                cwd=str(self.studio_root),
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=AVATAR_RENDER_TIMEOUT_SECONDS,
            )
            if completed.returncode != 0:
                raise RuntimeError((completed.stderr or completed.stdout)[-1600:])
            payload = self._parse_json(completed.stdout)
            return self._result_from_payload(payload, backend, segment_id)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def _result_from_payload(self, payload: dict, backend: str, segment_id: str) -> AvatarRenderResult:
        source = Path(payload["output_video_path"])
        if not source.is_file():
            raise FileNotFoundError(f"avatar output missing: {source}")
        filename = f"{segment_id}-{backend}.mp4"
        target = self.output_dir / filename
        shutil.copyfile(source, target)
        browser_target = self._create_browser_video(target, segment_id, backend)
        return AvatarRenderResult(
            backend=backend,
            video_url=f"/api/avatar-video/{browser_target.name}",
            video_path=browser_target,
            duration_seconds=float(payload.get("duration_seconds") or 0.0),
            frame_count=int(payload.get("frame_count") or 0),
        )

    def _find_browser_ffmpeg(self) -> Path | None:
        venv_lib = self.studio_root / "Software" / "python-venv" / "lib"
        candidates = sorted(
            venv_lib.glob("python*/site-packages/imageio_ffmpeg/binaries/ffmpeg-*")
        )
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        return None

    def _create_browser_video(self, source: Path, segment_id: str, backend: str) -> Path:
        if self.browser_ffmpeg is None:
            return source
        target = self.output_dir / f"{segment_id}-{backend}.webm"
        completed = subprocess.run(
            [
                str(self.browser_ffmpeg),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-c:v",
                "libvpx-vp9",
                "-deadline",
                "realtime",
                "-cpu-used",
                "6",
                "-row-mt",
                "1",
                "-b:v",
                "0",
                "-crf",
                "34",
                "-c:a",
                "libopus",
                "-b:a",
                "96k",
                str(target),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if completed.returncode == 0 and target.is_file() and target.stat().st_size > 0:
            return target
        target.unlink(missing_ok=True)
        print(f"browser video conversion failed: {(completed.stderr or completed.stdout)[-600:]}", flush=True)
        return source

    def _render_with_worker(self, backend: str, audio_path: Path, segment_id: str, work_dir: Path) -> dict:
        process = self._ensure_worker(backend)
        request = {
            "portrait": str(self.portrait_image),
            "audio": str(audio_path),
            "output_dir": str(work_dir),
            "fps": 25,
            "width": 512,
            "height": 512,
            "max_duration": 30,
            "extra": {
                "sample_steps": AVATAR_FLASHHEAD_SAMPLE_STEPS,
            },
            "emit_frames": False,
            "emit_segments": False,
            "segment_id": segment_id,
            "correlation_id": segment_id,
        }
        if not process.stdin or not process.stdout:
            raise RuntimeError(f"avatar worker pipe unavailable: {backend}")
        process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        process.stdin.flush()

        deadline = time.monotonic() + AVATAR_RENDER_TIMEOUT_SECONDS
        prefix = "SPARKLIVE_AVATAR_RESULT "
        while time.monotonic() < deadline:
            if process.poll() is not None:
                with self._worker_lock:
                    if self._workers.get(backend) is process:
                        self._workers.pop(backend, None)
                raise RuntimeError(f"avatar worker exited: {backend}")
            remaining = max(0.1, deadline - time.monotonic())
            readable, _, _ = select.select([process.stdout], [], [], min(1.0, remaining))
            if not readable:
                continue
            line = process.stdout.readline()
            if not line:
                continue
            if prefix not in line:
                print(f"avatar worker {backend}: {line.rstrip()}", flush=True)
                continue
            response = json.loads(line.split(prefix, 1)[1])
            if not response.get("ok"):
                raise RuntimeError(str(response.get("error") or "avatar worker failed"))
            return response["result"]

        process.kill()
        with self._worker_lock:
            if self._workers.get(backend) is process:
                self._workers.pop(backend, None)
        raise TimeoutError(f"avatar worker timed out after {AVATAR_RENDER_TIMEOUT_SECONDS}s: {backend}")

    def _ensure_worker(self, backend: str) -> subprocess.Popen[str]:
        with self._worker_lock:
            process = self._workers.get(backend)
            if process is not None and process.poll() is None:
                return process
        command = [
            str(self.studio_python),
            "-m",
            "sparklive.avatar_streaming.service",
            "--backend",
            backend,
            "--worker",
        ]
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{self.studio_src}{os.pathsep}{env.get('PYTHONPATH', '')}"
        env["PYTHONUNBUFFERED"] = "1"
        process = subprocess.Popen(
            command,
            cwd=str(self.studio_root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with self._worker_lock:
            self._workers[backend] = process
        return process

    def _parse_json(self, stdout: str) -> dict:
        start = stdout.find("{")
        end = stdout.rfind("}")
        if start < 0 or end < start:
            raise RuntimeError(f"avatar renderer returned no JSON: {stdout[-600:]}")
        return json.loads(stdout[start : end + 1])

    def _flashhead_ready(self) -> bool:
        return all(path.is_file() for path in self._flashhead_required_files())

    def _flashhead_required_files(self) -> list[Path]:
        root = self.studio_root / "Software" / "models" / "avatar"
        return [
            root / "SoulX-FlashHead-1_3B" / "Model_Lite" / "diffusion_pytorch_model.safetensors",
            root / "SoulX-FlashHead-1_3B" / "Model_Lite" / "config.json",
            root / "SoulX-FlashHead-1_3B" / "VAE_LTX" / "diffusion_pytorch_model.safetensors",
            root / "SoulX-FlashHead-1_3B" / "VAE_LTX" / "config.json",
            root / "wav2vec2-base-960h" / "config.json",
            root / "wav2vec2-base-960h" / "preprocessor_config.json",
        ]

    def _musetalk_ready(self) -> bool:
        return all(path.is_file() for path in self._musetalk_required_files())

    def _musetalk_required_files(self) -> list[Path]:
        root = self.studio_root / "Software" / "models" / "avatar" / "musetalk"
        return [
            root / "musetalkV15" / "unet.pth",
            root / "musetalkV15" / "musetalk.json",
            root / "sd-vae" / "config.json",
            root / "whisper" / "config.json",
            root / "whisper" / "preprocessor_config.json",
            root / "dwpose" / "dw-ll_ucoco_384.pth",
            root / "face-parse-bisent" / "79999_iter.pth",
            root / "face-parse-bisent" / "resnet18-5c106cde.pth",
        ]

    def _live2d_required_files(self) -> list[Path]:
        return [
            LIVE2D_CORE_SCRIPT,
            LIVE2D_MODEL_DIR / "Mao.model3.json",
            LIVE2D_MODEL_DIR / "Mao.cdi3.json",
            LIVE2D_MODEL_DIR / "Mao.moc3",
            LIVE2D_MODEL_DIR / "Mao.physics3.json",
            LIVE2D_MODEL_DIR / "Mao.pose3.json",
            LIVE2D_MODEL_DIR / "Mao.2048" / "texture_00.png",
            LIVE2D_MODEL_DIR / "motions" / "sample_01.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "mtn_01.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "mtn_02.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "mtn_03.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "mtn_04.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "special_01.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "special_02.motion3.json",
            LIVE2D_MODEL_DIR / "motions" / "special_03.motion3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_01.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_02.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_03.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_04.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_05.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_06.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_07.exp3.json",
            LIVE2D_MODEL_DIR / "expressions" / "exp_08.exp3.json",
        ]

    def _ensure_default_portrait(self) -> None:
        if self.portrait_image.is_file():
            return
        width = 512
        height = 512
        rows: list[bytes] = []
        for y in range(height):
            row = bytearray([0])
            for x in range(width):
                dx = (x - width / 2) / (width / 2)
                dy = (y - height / 2) / (height / 2)
                skin = dx * dx * 0.85 + (dy + 0.08) * (dy + 0.08) * 1.4 < 0.36
                hair = dx * dx * 1.1 + (dy + 0.32) * (dy + 0.32) * 1.1 < 0.34 and y < 255
                body = y > 330 and abs(dx) < 0.58
                if hair:
                    color = (47, 31, 45)
                elif skin:
                    color = (236, 188, 158)
                elif body:
                    color = (34, 58, 82)
                else:
                    color = (24 + y // 24, 33 + x // 32, 48 + y // 20)
                if skin and 205 < y < 222 and 190 < x < 220:
                    color = (20, 24, 30)
                if skin and 205 < y < 222 and 292 < x < 322:
                    color = (20, 24, 30)
                if skin and 292 < y < 306 and 220 < x < 292:
                    color = (118, 35, 54)
                row.extend(color)
            rows.append(bytes(row))
        raw = b"".join(rows)
        png = self._png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        png += self._png_chunk(b"IDAT", zlib.compress(raw, 9))
        png += self._png_chunk(b"IEND", b"")
        self.portrait_image.parent.mkdir(parents=True, exist_ok=True)
        self.portrait_image.write_bytes(b"\x89PNG\r\n\x1a\n" + png)

    def _png_chunk(self, kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
