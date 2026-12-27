"""Krikbuzz Live FastAPI application entrypoint.

Run with one worker:
    uvicorn app.main:app --host 0.0.0.0 --port 8000

The lifespan creates tables (idempotent), seeds the demo match/admin, starts the
single commentary worker and the single demo simulator, and stops both cleanly.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text

from .ai_service import AIService
from .config import get_settings
from .database import AsyncSessionLocal, engine
from .models import Base
from .routers import admin, auth, chat, matches, predictions
from .seed import DEMO_MATCH_ID, seed_all
from .services.commentary_worker import CommentaryWorker
from .services.match_service import MatchService
from .simulator import DemoSimulator
from .websocket_manager import WebSocketManager

logger = logging.getLogger("krikbuzz.main")
settings = get_settings()

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_frontend_dist() -> Path | None:
    candidates: list[Path] = []
    if settings.frontend_dist_dir:
        candidates.append(Path(settings.frontend_dist_dir))
    candidates.extend([_REPO_ROOT / "frontend" / "dist", Path.cwd() / "frontend" / "dist"])
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_for_startup()

    # Reliable idempotent initialisation. create_all creates missing tables and never drops data.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        await seed_all(db, settings)

    hub = WebSocketManager(
        AsyncSessionLocal,
        client_queue_size=settings.websocket_client_queue_size,
        send_timeout_seconds=settings.websocket_send_timeout_seconds,
    )
    ai_service = AIService(settings)
    commentary_worker = CommentaryWorker(
        AsyncSessionLocal, hub, ai_service, queue_size=settings.commentary_queue_size
    )
    match_service = MatchService(AsyncSessionLocal, hub, commentary_worker)

    app.state.ws_manager = hub
    app.state.ai_service = ai_service
    app.state.commentary_worker = commentary_worker
    app.state.match_service = match_service
    app.state.chat_locks = {}
    app.state.simulator = None

    commentary_worker.start()
    simulator: DemoSimulator | None = None
    if settings.simulator_enabled:
        simulator = DemoSimulator(
            deliver=match_service.simulate_delivery,
            match_id=DEMO_MATCH_ID,
            interval_seconds=settings.simulator_interval_seconds,
        )
        simulator.start()
        app.state.simulator = simulator

    logger.info(
        "Krikbuzz Live started (env=%s, simulator=%s, ai=%s)",
        settings.app_env,
        settings.simulator_enabled,
        ai_service.provider_name or "deterministic-fallback",
    )
    try:
        yield
    finally:
        if simulator is not None:
            await simulator.stop()
        await commentary_worker.stop()
        await engine.dispose()


app = FastAPI(
    title="Krikbuzz Live API",
    version="1.0.0",
    description="Real-time cricket match centre with WebSocket replay, predictions and grounded AI.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    # Log the type server-side; never return stack traces or internals to clients.
    logger.error("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(auth.router)
app.include_router(matches.router)
app.include_router(matches.ws_router)
app.include_router(predictions.router)
app.include_router(chat.router)
app.include_router(admin.router)


@app.get("/api/health", tags=["health"])
async def health() -> dict:
    return {"status": "ok"}


@app.get("/api/meta", tags=["health"])
async def meta(request: Request) -> dict:
    ai: AIService = request.app.state.ai_service
    return {
        "app": settings.app_name,
        "environment": settings.app_env,
        "demo_match_id": DEMO_MATCH_ID,
        "ai": {
            "llm_configured": ai.llm_configured,
            "provider": ai.provider_name,
            "model": ai.model_name,
            "mode": "llm" if ai.llm_configured else "deterministic_fallback",
        },
        "simulator": {
            "enabled": settings.simulator_enabled,
            "interval_seconds": settings.simulator_interval_seconds,
            "overs_per_innings": settings.overs_per_innings,
        },
    }


@app.get("/api/db-health", include_in_schema=False)
async def db_health() -> dict:
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        return {"database": "ok"}
    except Exception:
        return JSONResponse(status_code=503, content={"database": "unavailable"})


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_frontend(full_path: str):
    """Serve the built React SPA from FastAPI (single origin for HTML, API and /ws)."""
    if full_path == "api" or full_path.startswith("api/") or full_path == "ws" or full_path.startswith("ws/"):
        raise HTTPException(status_code=404, detail="Not found")

    dist = _resolve_frontend_dist()
    if dist is None:
        raise HTTPException(
            status_code=404,
            detail="Frontend build not found. Run 'npm run build' inside frontend/ (or use the Vite dev server).",
        )

    if full_path:
        candidate = (dist / full_path).resolve()
        try:
            candidate.relative_to(dist)
        except ValueError:
            raise HTTPException(status_code=404, detail="Not found")
        if candidate.is_file():
            headers = {"Cache-Control": "no-cache"}
            if full_path.startswith("assets/"):
                headers = {"Cache-Control": "public, max-age=31536000, immutable"}
            return FileResponse(candidate, headers=headers)
        # Missing files with an extension (icons, robots.txt, ...) should be a real 404.
        if "." in Path(full_path).name:
            raise HTTPException(status_code=404, detail="Not found")

    return FileResponse(dist / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})
