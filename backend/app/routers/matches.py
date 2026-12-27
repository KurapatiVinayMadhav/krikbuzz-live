"""Match reads, ball history, leaderboard, chat history, Ask the Match and /ws."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..models import Ball, Match
from ..schemas import AskRequest
from ..services.ask_service import ask_match
from ..services.stats_service import (
    build_match_summary,
    fetch_leaderboard,
    list_recent_chat,
    serialize_ball,
)

logger = logging.getLogger("krikbuzz.matches")

router = APIRouter(prefix="/api", tags=["matches"])
ws_router = APIRouter(tags=["websocket"])

MAX_SEQ = 2_147_483_647  # PostgreSQL INTEGER upper bound


async def _require_match(db: AsyncSession, match_id: str) -> Match:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")
    return match


@router.get("/matches")
async def list_matches(db: AsyncSession = Depends(get_db)) -> list[dict]:
    match_ids = list((await db.scalars(select(Match.id).order_by(Match.created_at.asc()))).all())
    matches = []
    for match_id in match_ids:
        summary = await build_match_summary(db, match_id)
        if summary is not None:
            matches.append(summary)
    return matches


@router.get("/matches/{match_id}")
async def get_match(match_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    summary = await build_match_summary(db, match_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Match not found")
    return summary


@router.get("/matches/{match_id}/balls")
async def get_balls(
    match_id: str,
    since: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _require_match(db, match_id)
    clamped = min(since, MAX_SEQ)
    rows = list(
        (
            await db.scalars(
                select(Ball)
                .where(Ball.match_id == match_id, Ball.seq > clamped)
                .order_by(Ball.seq.asc())
            )
        ).all()
    )
    return {"balls": [serialize_ball(ball) for ball in rows]}


@router.get("/matches/{match_id}/leaderboard")
async def get_leaderboard(match_id: str, db: AsyncSession = Depends(get_db)) -> list[dict]:
    await _require_match(db, match_id)
    return await fetch_leaderboard(db, match_id)


@router.get("/matches/{match_id}/chat")
async def get_chat_history(
    match_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _require_match(db, match_id)
    return {"messages": await list_recent_chat(db, match_id, limit)}


@router.post("/matches/{match_id}/ask")
async def ask_the_match(
    match_id: str,
    payload: AskRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _require_match(db, match_id)
    try:
        return await ask_match(db, match_id, payload.question, request.app.state.ai_service)
    except LookupError:
        raise HTTPException(status_code=404, detail="Match not found")


@ws_router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Exact contract path: /ws?matchId=demo&since=12"""
    match_id = websocket.query_params.get("matchId")
    raw_since = websocket.query_params.get("since")

    if not match_id:
        await websocket.accept()
        await websocket.send_json({"type": "error", "detail": "matchId query parameter is required"})
        await websocket.close(code=1008)
        return

    since = 0
    if raw_since is not None and raw_since != "":
        if not raw_since.isdigit():
            await websocket.accept()
            await websocket.send_json(
                {"type": "error", "detail": "since must be a non-negative integer"}
            )
            await websocket.close(code=1008)
            return
        since = min(int(raw_since), MAX_SEQ)

    manager = websocket.app.state.ws_manager
    try:
        await manager.handle_connection(websocket, match_id, since)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("WebSocket handler ended: %s", type(exc).__name__)
