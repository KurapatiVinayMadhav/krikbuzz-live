"""Prediction submission, atomic locking, scoring and voiding."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .cricket_engine import bucket_for_runs, prediction_points
from .models import Match, MatchState, Prediction, User
from .schemas import PredictionCreate
from .services.stats_service import serialize_prediction


class PredictionError(Exception):
    """Base class for prediction errors mapped to HTTP responses in the router."""

    status_code = 400


class MatchNotFoundError(PredictionError):
    status_code = 404


class PredictionLockedError(PredictionError):
    status_code = 409


class DuplicatePredictionError(PredictionError):
    status_code = 409


class InvalidPredictionError(PredictionError):
    status_code = 422


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def submit_prediction(
    db: AsyncSession, match_id: str, user: User, payload: PredictionCreate
) -> tuple[Prediction, int]:
    """Submit one prediction for the current cycle.

    The MatchState row is locked FOR UPDATE. Ball processing takes the same lock
    before it can start an over, so either:
      - the prediction commits first and is scored when the over ends, or
      - the first ball commits first and the prediction sees the over as locked.
    """
    try:
        # Lock the match state row for this whole transaction.
        state = await db.scalar(
            select(MatchState).where(MatchState.match_id == match_id).with_for_update()
        )
        if state is None:
            raise MatchNotFoundError("Match not found")

        match = await db.get(Match, match_id)
        if match is None:
            raise MatchNotFoundError("Match not found")

        if payload.innings != state.innings:
            raise PredictionLockedError(
                f"Predictions are only open for the current innings (innings {state.innings})"
            )
        if payload.over > match.overs_per_innings:
            raise InvalidPredictionError(
                f"Over must be between 1 and {match.overs_per_innings} for this match"
            )

        first_open_over = state.current_over + 1 if state.over_has_delivery else state.current_over
        if payload.over < first_open_over:
            raise PredictionLockedError(
                f"Over {payload.over} has already started and is locked. First open over: {first_open_over}"
            )

        existing = await db.scalar(
            select(Prediction.id).where(
                Prediction.match_id == match_id,
                Prediction.cycle == state.cycle,
                Prediction.innings == payload.innings,
                Prediction.over_number == payload.over,
                Prediction.user_id == user.id,
            )
        )
        if existing is not None:
            raise DuplicatePredictionError(
                f"You already predicted over {payload.over} of innings {payload.innings}"
            )

        prediction = Prediction(
            match_id=match_id,
            cycle=state.cycle,
            innings=payload.innings,
            over_number=payload.over,
            user_id=user.id,
            bucket=payload.bucket,
            status="pending",
            points_awarded=0,
        )
        db.add(prediction)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            raise DuplicatePredictionError(
                f"You already predicted over {payload.over} of innings {payload.innings}"
            )

        points_total = int(
            await db.scalar(
                select(func.coalesce(func.sum(Prediction.points_awarded), 0)).where(
                    Prediction.match_id == match_id, Prediction.user_id == user.id
                )
            )
            or 0
        )
        await db.commit()
        await db.refresh(prediction)
        return prediction, points_total
    except PredictionError:
        await db.rollback()
        raise


async def finalize_over_predictions(
    db: AsyncSession,
    *,
    match_id: str,
    cycle: int,
    innings: int,
    over_number: int,
    actual_runs: int,
) -> int:
    """Score every pending prediction for a finished over. Must run inside the ball transaction."""
    pending = list(
        (
            await db.scalars(
                select(Prediction)
                .where(
                    Prediction.match_id == match_id,
                    Prediction.cycle == cycle,
                    Prediction.innings == innings,
                    Prediction.over_number == over_number,
                    Prediction.status == "pending",
                )
                .with_for_update()
            )
        ).all()
    )
    if not pending:
        return 0
    actual_bucket = bucket_for_runs(actual_runs)
    now = _utcnow()
    for prediction in pending:
        prediction.points_awarded = prediction_points(prediction.bucket, actual_runs)
        prediction.status = "scored"
        prediction.actual_bucket = actual_bucket
        prediction.actual_runs = actual_runs
        prediction.scored_at = now
    await db.flush()
    return len(pending)


async def void_pending_predictions(
    db: AsyncSession, *, match_id: str, cycle: int, innings: int
) -> int:
    """Void predictions for overs that will never be bowled (innings ended early)."""
    result = await db.execute(
        update(Prediction)
        .where(
            Prediction.match_id == match_id,
            Prediction.cycle == cycle,
            Prediction.innings == innings,
            Prediction.status == "pending",
        )
        .values(status="void", points_awarded=0, scored_at=_utcnow())
    )
    return int(result.rowcount or 0)


async def get_user_points(db: AsyncSession, match_id: str, user_id: str) -> int:
    return int(
        await db.scalar(
            select(func.coalesce(func.sum(Prediction.points_awarded), 0)).where(
                Prediction.match_id == match_id, Prediction.user_id == user_id
            )
        )
        or 0
    )


async def get_user_predictions(db: AsyncSession, match_id: str, user: User) -> dict:
    rows = list(
        (
            await db.scalars(
                select(Prediction)
                .where(Prediction.match_id == match_id, Prediction.user_id == user.id)
                .order_by(Prediction.cycle.desc(), Prediction.innings.asc(), Prediction.over_number.asc())
            )
        ).all()
    )
    points_total = await get_user_points(db, match_id, user.id)
    return {
        "match_id": match_id,
        "points_total": points_total,
        "predictions": [serialize_prediction(row) for row in rows],
    }
