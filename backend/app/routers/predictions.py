"""Prediction submission and personal prediction history."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user
from ..models import Match, User
from ..prediction_service import PredictionError, get_user_predictions, submit_prediction
from ..schemas import PredictionCreate
from ..services.stats_service import fetch_leaderboard, serialize_prediction

router = APIRouter(prefix="/api/matches", tags=["predictions"])


@router.post("/{match_id}/predictions")
async def create_prediction(
    match_id: str,
    payload: PredictionCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        prediction, points_total = await submit_prediction(db, match_id, user, payload)
    except PredictionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    # A new predictor changes the leaderboard's prediction counts (points may still be zero).
    leaderboard = await fetch_leaderboard(db, match_id)
    request.app.state.ws_manager.broadcast(
        match_id,
        {"type": "leaderboard", "match_id": match_id, "leaderboard": leaderboard},
    )

    data = serialize_prediction(prediction)
    return {
        **data,
        "prediction": data,
        "points_total": points_total,
        "message": f"Prediction saved for over {prediction.over_number} of innings {prediction.innings}",
    }


@router.get("/{match_id}/predictions/me")
async def my_predictions(
    match_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")
    return await get_user_predictions(db, match_id, user)
