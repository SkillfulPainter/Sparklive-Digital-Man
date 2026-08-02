from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.avatar_renderer import AVATAR_VIDEO_DIR
from backend.config import AUDIO_DIR, FRONTEND_DIST, PRODUCTS_FILE
from backend.engine import EventHub, LiveEngine
from backend.products import load_products, save_products
from backend.schemas import (
    AvatarBackendSwitchRequest,
    CommentCreateRequest,
    ControlResponse,
    DebugSpeakRequest,
    PlaybackEventRequest,
    PlaybackPauseRequest,
    Product,
    SaveProductsRequest,
    VoiceCloneRequest,
    VoiceSwitchRequest,
)


app = FastAPI(title="SparkLive Digital Man")
hub = EventHub()
engine = LiveEngine(load_products(), hub)


@app.on_event("startup")
async def on_startup() -> None:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    PRODUCTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    save_products(engine.products)
    await engine.start()


@app.on_event("shutdown")
async def on_shutdown() -> None:
    await engine.stop()


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/state")
async def get_state():
    return engine.snapshot().model_dump(mode="json")


@app.get("/api/avatar-status")
async def get_avatar_status() -> dict[str, object]:
    return engine.avatar_status()


@app.get("/api/voices")
async def get_voices():
    return engine.voice_status().model_dump(mode="json")


@app.get("/api/products")
async def get_products() -> dict[str, object]:
    return {"products": [product.model_dump(mode="json") for product in engine.products]}


@app.put("/api/products")
async def put_products(request: SaveProductsRequest) -> dict[str, str]:
    await engine.set_products(request.products)
    return {"ok": True, "message": "saved"}


@app.post("/api/comments")
async def post_comment(request: CommentCreateRequest):
    comment = await engine.add_comment(request)
    return comment.model_dump(mode="json")


@app.post("/api/control/start")
async def start_control() -> ControlResponse:
    await engine.resume()
    return ControlResponse(ok=True, message="直播已启动")


@app.post("/api/control/pause")
async def pause_control(request: PlaybackPauseRequest | None = None) -> ControlResponse:
    return await engine.pause(request)


@app.post("/api/control/resume")
async def resume_control() -> ControlResponse:
    return await engine.resume()


@app.post("/api/playback/events")
async def playback_event(request: PlaybackEventRequest) -> ControlResponse:
    return await engine.report_playback(request)


@app.post("/api/control/next-product")
async def next_product() -> ControlResponse:
    return await engine.next_product()


@app.post("/api/control/avatar-backend")
async def switch_avatar_backend(request: AvatarBackendSwitchRequest) -> ControlResponse:
    return await engine.set_avatar_backend(request)


@app.post("/api/control/voice")
async def switch_voice(request: VoiceSwitchRequest) -> ControlResponse:
    result = await engine.set_voice(request)
    if not result.ok:
        raise HTTPException(status_code=404, detail=result.message)
    return result


@app.post("/api/voices/clone")
async def clone_voice(request: VoiceCloneRequest):
    try:
        profile = await engine.clone_voice(request)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return profile.model_dump(mode="json")


@app.post("/api/control/force-line")
async def force_line(request: DebugSpeakRequest):
    text = request.text or "这是一条管理员强制播报。"
    if request.mode == "director":
        return await engine.set_director_note(text)
    segment = await engine.force_next_turn(text)
    return segment.model_dump(mode="json")


@app.post("/api/control/reset")
async def reset_context() -> ControlResponse:
    await engine.rebuild_products(engine.products)
    return ControlResponse(ok=True, message="上下文已重置")


@app.get("/api/audio/{filename}")
async def get_audio(filename: str):
    path = AUDIO_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="audio not found")
    return FileResponse(
        path,
        media_type="audio/mpeg",
        filename=filename,
        headers={"Cache-Control": "public, max-age=3600, immutable"},
    )


@app.get("/api/avatar-video/{filename}")
async def get_avatar_video(filename: str):
    path = AVATAR_VIDEO_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="avatar video not found")
    return FileResponse(
        path,
        media_type="video/webm" if path.suffix.lower() == ".webm" else "video/mp4",
        filename=filename,
        headers={"Cache-Control": "public, max-age=3600, immutable"},
    )


@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket):
    await hub.connect(websocket)
    await websocket.send_text(
        json.dumps({"type": "state", "payload": engine.snapshot().model_dump(mode="json")}, ensure_ascii=False)
    )
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(websocket)


assets_dir = FRONTEND_DIST / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

for static_dir_name in ("cubism", "models"):
    static_dir = FRONTEND_DIST / static_dir_name
    if static_dir.exists():
        app.mount(f"/{static_dir_name}", StaticFiles(directory=static_dir), name=static_dir_name)


@app.get("/{full_path:path}")
async def spa(full_path: str):
    if full_path.startswith("api/") or full_path.startswith("ws/"):
        raise HTTPException(status_code=404, detail="Not found")
    index = FRONTEND_DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"message": "frontend not built yet"})
