"""Admin-only manual delivery simulation."""
from __future__ import annotations

import random

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..cricket_engine import DeliveryInput
from ..database import get_db
from ..dependencies import require_admin
from ..models import User
from ..schemas import ManualDeliveryRequest
from ..services.match_service import MatchNotFoundError
from ..services.stats_service import build_match_summary

router = APIRouter(prefix="/api/matches", tags=["admin"])


@router.post("/{match_id}/simulate")
async def simulate_delivery(
    match_id: str,
    request: Request,
    payload: ManualDeliveryRequest | None = None,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Generate one delivery through the same authoritative engine as the simulator.

    An empty body lets the server generate a realistic random delivery. A JSON body
    can specify runs (off the bat), extra_type, is_wicket and wicket_type.
    """
    delivery = None
    if payload is not None:
        delivery = DeliveryInput(
            runs_off_bat=payload.runs,
            extra_type=payload.extra_type,
            is_wicket=payload.is_wicket,
            wicket_type=payload.wicket_type,
        )

    try:
        outcome = await request.app.state.match_service.simulate_delivery(match_id, delivery)
    except MatchNotFoundError:
        raise HTTPException(status_code=404, detail="Match not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    summary = await build_match_summary(db, match_id)
    return {**outcome.ball_event, "ball": outcome.ball_event, "match": summary}
