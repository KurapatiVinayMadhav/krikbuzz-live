"""Fan chat: authentication, DB-backed rate limit, AI moderation, persistence, broadcast."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user
from ..models import ChatMessage, Match, User
from ..moderation_service import moderate_text
from ..schemas import ChatCreate

router = APIRouter(prefix="/api/matches", tags=["chat"])

RATE_LIMIT_MAX_MESSAGES = 5
RATE_LIMIT_WINDOW_SECONDS = 10


def _serialize_message(row: ChatMessage) -> dict:
    return {
        "id": row.id,
        "match_id": row.match_id,
        "user_id": row.user_id,
        "user_name": row.user_name,
        "text": row.text,
        "moderation_mode": row.moderation_mode,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/{match_id}/chat")
async def send_chat_message(
    match_id: str,
    payload: ChatCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")

    # Per-user asyncio lock closes the check-then-insert race within this process.
    # The count itself comes from persisted messages, so it survives restarts.
    locks: dict[str, asyncio.Lock] = request.app.state.chat_locks
    lock = locks.setdefault(user.id, asyncio.Lock())
    async with lock:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS)
        recent_count = int(
            await db.scalar(
                select(func.count(ChatMessage.id)).where(
                    ChatMessage.user_id == user.id, ChatMessage.created_at >= cutoff
                )
            )
            or 0
        )
        if recent_count >= RATE_LIMIT_MAX_MESSAGES:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded: maximum {RATE_LIMIT_MAX_MESSAGES} messages "
                    f"every {RATE_LIMIT_WINDOW_SECONDS} seconds"
                ),
                headers={"Retry-After": str(RATE_LIMIT_WINDOW_SECONDS)},
            )

        moderation = await moderate_text(payload.text, request.app.state.ai_service)
        if not moderation.allowed:
            # Blocked content is never stored or broadcast. Only a generic reason is returned.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Message blocked by moderation. Please keep fan chat respectful.",
            )

        message = ChatMessage(
            match_id=match_id,
            user_id=user.id,
            user_name=user.name,
            text=payload.text,
            moderation_mode=moderation.mode,
        )
        db.add(message)
        await db.commit()
        await db.refresh(message)

        event = _serialize_message(message)
        # Broadcast only after the message is safely persisted.
        request.app.state.ws_manager.broadcast(
            match_id,
            {"type": "chat", "match_id": match_id, "message": event},
        )
        return {**event, "message": event}
