"""Authoritative delivery processor: applies cricket rules and persists a ball.

Both the automatic simulator and the admin manual-simulation endpoint call
``MatchService.simulate_delivery``. A per-match asyncio lock (single process)
and a database row lock on MatchState (SELECT ... FOR UPDATE) serialise sequence
allocation, over locking, prediction scoring and state transitions.
"""
from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..cricket_engine import DeliveryInput, InningsRuntime, apply_delivery
from ..models import Ball, Innings, Match, MatchState, Player
from ..prediction_service import finalize_over_predictions, void_pending_predictions
from ..simulator import generate_delivery
from ..websocket_manager import WebSocketManager
from .commentary_worker import CommentaryWorker
from .stats_service import build_match_summary, fetch_leaderboard, serialize_ball

logger = logging.getLogger("krikbuzz.match")


class MatchNotFoundError(Exception):
    pass


@dataclass
class DeliveryOutcome:
    match_id: str
    ball_event: dict
    leaderboard_changed: bool
    over_started: bool
    over: int
    ball_innings: int
    ball_cycle: int
    status_reason: str
    match_complete: bool
    result_summary: str | None


def _sorted_lineup(players: list[Player], team: str) -> list[Player]:
    return sorted((p for p in players if p.team == team), key=lambda p: p.batting_order)


def _sorted_bowlers(players: list[Player], team: str) -> list[Player]:
    return sorted(
        (p for p in players if p.team == team and p.bowling_order is not None),
        key=lambda p: p.bowling_order,
    )


def _result_summary(match: Match, state: MatchState, runs: int, wickets: int, batting_size: int) -> str:
    first_total = state.first_innings_runs or 0
    target = state.target if state.target is not None else first_total + 1
    if runs >= target:
        margin = (batting_size - 1) - wickets
        suffix = "s" if margin != 1 else ""
        return f"{match.team_away} won by {margin} wicket{suffix}"
    if runs == target - 1:
        return "Match tied"
    margin = (target - 1) - runs
    suffix = "s" if margin != 1 else ""
    return f"{match.team_home} won by {margin} run{suffix}"


class MatchService:
    def __init__(
        self,
        session_factory,
        hub: WebSocketManager,
        commentary_worker: CommentaryWorker,
        rng: random.Random | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._hub = hub
        self._commentary = commentary_worker
        self._rng = rng or random.Random()
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, match_id: str) -> asyncio.Lock:
        lock = self._locks.get(match_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[match_id] = lock
        return lock

    async def simulate_delivery(
        self, match_id: str, delivery: DeliveryInput | None = None
    ) -> DeliveryOutcome:
        """Persist + broadcast one delivery. Used by the simulator and admin endpoint."""
        async with self._lock_for(match_id):
            chosen = delivery if delivery is not None else generate_delivery(self._rng)
            outcome = await self._persist_delivery(match_id, chosen)
            await self._publish(outcome)
            return outcome

    # ------------------------------------------------------------------
    # Persistence (one database transaction)
    # ------------------------------------------------------------------
    async def _persist_delivery(self, match_id: str, delivery: DeliveryInput) -> DeliveryOutcome:
        async with self._session_factory() as db:
            try:
                outcome = await self._persist_in_transaction(db, match_id, delivery)
                await db.commit()
            except Exception:
                await db.rollback()
                raise
            # expire_on_commit=False keeps attributes loaded; refresh commentary defaults not needed.
            # Load the persisted ball once more so server defaults (created_at, id) are populated.
            ball = await db.scalar(
                select(Ball).where(Ball.match_id == match_id, Ball.seq == outcome["seq"])
            )
            event = serialize_ball(ball)
            return DeliveryOutcome(
                match_id=match_id,
                ball_event=event,
                leaderboard_changed=outcome["leaderboard_changed"],
                over_started=outcome["over_started"],
                over=outcome["over"],
                ball_innings=outcome["ball_innings"],
                ball_cycle=outcome["ball_cycle"],
                status_reason=outcome["status_reason"],
                match_complete=outcome["match_complete"],
                result_summary=outcome["result_summary"],
            )

    async def _persist_in_transaction(
        self, db: AsyncSession, match_id: str, delivery: DeliveryInput
    ) -> dict:
        match = await db.get(Match, match_id)
        if match is None:
            raise MatchNotFoundError(match_id)
        state = await db.scalar(
            select(MatchState).where(MatchState.match_id == match_id).with_for_update()
        )
        if state is None:
            raise MatchNotFoundError(match_id)

        players = list(
            (await db.scalars(select(Player).where(Player.match_id == match_id).order_by(Player.batting_order))).all()
        )

        ball_cycle = state.cycle
        ball_innings = state.innings
        batting_team = match.team_home if ball_innings == 1 else match.team_away
        bowling_team = match.team_away if ball_innings == 1 else match.team_home
        batting_lineup = _sorted_lineup(players, batting_team)
        bowling_team_players = _sorted_lineup(players, bowling_team)
        bowlers = _sorted_bowlers(players, bowling_team)
        if len(batting_lineup) < 2 or len(bowling_team_players) < 2 or not bowlers:
            raise RuntimeError("Match squads are incomplete")

        # Ensure a current bowler is always set (e.g. after a fresh seed or a cycle reset).
        bowler = next((p for p in players if p.id == state.bowler_id), None)
        if bowler is None or bowler.team != bowling_team:
            bowler = bowlers[0]
            state.bowler_id = bowler.id

        runtime = InningsRuntime(
            innings=state.innings,
            cycle=state.cycle,
            runs=state.runs,
            wickets=state.wickets,
            legal_balls=state.legal_balls,
            current_over=state.current_over,
            balls_in_over=state.balls_in_over,
            over_has_delivery=state.over_has_delivery,
            striker_pos=state.striker_pos,
            non_striker_pos=state.non_striker_pos,
            next_batter_pos=state.next_batter_pos,
            target=state.target,
        )
        application = apply_delivery(
            runtime, delivery, batting_size=len(batting_lineup), max_overs=match.overs_per_innings
        )

        batter = batting_lineup[runtime.striker_pos]
        non_striker = batting_lineup[runtime.non_striker_pos]
        first_in_over = not state.over_has_delivery
        seq = state.last_seq + 1

        innings_row = await db.scalar(
            select(Innings).where(
                Innings.match_id == match_id,
                Innings.cycle == ball_cycle,
                Innings.innings_number == ball_innings,
            )
        )
        if innings_row is None:
            raise RuntimeError("Current innings row is missing")

        # Snapshots stored on the Ball row (must be captured before state transitions).
        snapshot_target = state.target
        snapshot_result: str | None = None
        ball_match_complete = False
        leaderboard_changed = False
        status_reason = "ball"

        async def finalize_current_over() -> None:
            nonlocal leaderboard_changed
            previous = int(
                await db.scalar(
                    select(func.coalesce(func.sum(Ball.runs), 0)).where(
                        Ball.match_id == match_id,
                        Ball.cycle == ball_cycle,
                        Ball.innings == ball_innings,
                        Ball.over_number == application.over,
                    )
                )
                or 0
            )
            actual_runs = previous + application.runs
            scored = await finalize_over_predictions(
                db,
                match_id=match_id,
                cycle=ball_cycle,
                innings=ball_innings,
                over_number=application.over,
                actual_runs=actual_runs,
            )
            if scored:
                leaderboard_changed = True

        if not application.innings_complete:
            # Normal delivery: persist the new runtime, and if the over ended finalize it.
            state.runs = application.score
            state.wickets = application.wickets
            state.legal_balls = application.legal_balls
            state.current_over = application.next_runtime.current_over
            state.balls_in_over = application.next_runtime.balls_in_over
            state.over_has_delivery = application.next_runtime.over_has_delivery
            state.striker_pos = application.next_runtime.striker_pos
            state.non_striker_pos = application.next_runtime.non_striker_pos
            state.next_batter_pos = application.next_runtime.next_batter_pos
            state.status = "live"

            innings_row.runs = application.score
            innings_row.wickets = application.wickets
            innings_row.legal_balls = application.legal_balls

            if application.over_complete:
                await finalize_current_over()
                status_reason = "over_complete"
                next_over = application.next_runtime.current_over
                next_bowler = bowlers[(next_over - 1) % len(bowlers)]
                state.bowler_id = next_bowler.id

        elif ball_innings == 1:
            # First innings finished (overs exhausted, all out, or target reached): start the chase.
            await finalize_current_over()
            await void_pending_predictions(db, match_id=match_id, cycle=ball_cycle, innings=ball_innings)

            innings_row.runs = application.score
            innings_row.wickets = application.wickets
            innings_row.legal_balls = application.legal_balls
            innings_row.status = "completed"
            innings_row.completed_at = datetime.now(timezone.utc)

            target = application.score + 1
            snapshot_target = target

            second_batting = _sorted_lineup(players, match.team_away)
            second_bowlers = _sorted_bowlers(players, match.team_home)
            if len(second_batting) < 2 or not second_bowlers:
                raise RuntimeError("Away squad is incomplete")

            state.innings = 2
            state.runs = 0
            state.wickets = 0
            state.legal_balls = 0
            state.current_over = 1
            state.balls_in_over = 0
            state.over_has_delivery = False
            state.striker_pos = 0
            state.non_striker_pos = 1
            state.next_batter_pos = 2
            state.bowler_id = second_bowlers[0].id
            state.status = "live"
            state.target = target
            state.first_innings_runs = application.score
            state.first_innings_wickets = application.wickets
            state.first_innings_balls = application.legal_balls

            db.add(
                Innings(
                    match_id=match_id,
                    cycle=ball_cycle,
                    innings_number=2,
                    batting_team=match.team_away,
                    bowling_team=match.team_home,
                    runs=0,
                    wickets=0,
                    legal_balls=0,
                    target=target,
                    status="live",
                )
            )
            status_reason = "innings_break"

        else:
            # Second innings finished: record the result and immediately start the next cycle.
            await finalize_current_over()
            await void_pending_predictions(db, match_id=match_id, cycle=ball_cycle, innings=ball_innings)

            innings_row.runs = application.score
            innings_row.wickets = application.wickets
            innings_row.legal_balls = application.legal_balls
            innings_row.status = "completed"
            innings_row.completed_at = datetime.now(timezone.utc)

            result = _result_summary(match, state, application.score, application.wickets, len(batting_lineup))
            snapshot_result = result
            ball_match_complete = True

            new_cycle = ball_cycle + 1
            first_batting = _sorted_lineup(players, match.team_home)
            first_bowlers = _sorted_bowlers(players, match.team_away)
            if len(first_batting) < 2 or not first_bowlers:
                raise RuntimeError("Home squad is incomplete")

            state.cycle = new_cycle
            state.innings = 1
            state.runs = 0
            state.wickets = 0
            state.legal_balls = 0
            state.current_over = 1
            state.balls_in_over = 0
            state.over_has_delivery = False
            state.striker_pos = 0
            state.non_striker_pos = 1
            state.next_batter_pos = 2
            state.bowler_id = first_bowlers[0].id
            state.status = "live"
            state.target = None
            state.first_innings_runs = None
            state.first_innings_wickets = None
            state.first_innings_balls = None
            state.last_result = result

            db.add(
                Innings(
                    match_id=match_id,
                    cycle=new_cycle,
                    innings_number=1,
                    batting_team=match.team_home,
                    bowling_team=match.team_away,
                    runs=0,
                    wickets=0,
                    legal_balls=0,
                    status="live",
                )
            )
            status_reason = "match_complete"

        state.last_seq = seq
        ball = Ball(
            match_id=match_id,
            cycle=ball_cycle,
            innings=ball_innings,
            seq=seq,
            over_number=application.over,
            ball_number=application.ball,
            batter_id=batter.id,
            bowler_id=bowler.id,
            batter=batter.name,
            bowler=bowler.name,
            striker=batter.name,
            non_striker=non_striker.name,
            batter_runs=application.batter_runs,
            extras=application.extras,
            extra_type=application.extra_type,
            runs=application.runs,
            is_wicket=application.is_wicket,
            wicket_type=application.wicket_type,
            is_legal=application.is_legal,
            score=application.score,
            wickets=application.wickets,
            legal_balls_after=application.legal_balls,
            over_complete=application.over_complete,
            innings_complete=application.innings_complete,
            match_complete=ball_match_complete,
            target=snapshot_target,
            batting_team=batting_team,
            bowling_team=bowling_team,
            result_summary=snapshot_result,
            commentary=None,
            commentary_source=None,
            commentary_status="pending",
        )
        db.add(ball)
        await db.flush()

        return {
            "seq": seq,
            "leaderboard_changed": leaderboard_changed,
            "over_started": first_in_over,
            "over": application.over,
            "ball_innings": ball_innings,
            "ball_cycle": ball_cycle,
            "status_reason": status_reason,
            "match_complete": ball_match_complete,
            "result_summary": snapshot_result,
        }

    # ------------------------------------------------------------------
    # Post-commit fan-out (ball first, AI commentary last / asynchronous)
    # ------------------------------------------------------------------
    async def _publish(self, outcome: DeliveryOutcome) -> None:
        match_id = outcome.match_id
        # 1. Ball is already persisted; broadcast it immediately.
        self._hub.broadcast(match_id, outcome.ball_event)
        # 2. Queue asynchronous commentary without awaiting it.
        self._commentary.enqueue(outcome.ball_event)
        # 3. Tell clients when a new over's predictions have just locked.
        if outcome.over_started:
            self._hub.broadcast(
                match_id,
                {
                    "type": "prediction_locked",
                    "match_id": match_id,
                    "cycle": outcome.ball_cycle,
                    "innings": outcome.ball_innings,
                    "over": outcome.over,
                },
            )
        # 4. Authoritative state snapshot and (if points changed) the fresh leaderboard.
        try:
            async with self._session_factory() as db:
                summary = await build_match_summary(db, match_id)
                leaderboard = await fetch_leaderboard(db, match_id) if outcome.leaderboard_changed else None
        except Exception as exc:
            logger.error("Post-ball summary failed for match=%s: %s", match_id, type(exc).__name__)
            return
        self._hub.broadcast(
            match_id,
            {
                "type": "match_status",
                "match_id": match_id,
                "reason": outcome.status_reason,
                "state": summary,
            },
        )
        if leaderboard is not None:
            self._hub.broadcast(
                match_id,
                {
                    "type": "leaderboard",
                    "match_id": match_id,
                    "leaderboard": leaderboard,
                },
            )
