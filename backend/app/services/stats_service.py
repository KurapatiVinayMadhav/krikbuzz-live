"""Match summaries, leaderboard queries and verified statistics.

Statistics are ALWAYS computed deterministically from persisted Ball rows in
Python/SQL. The LLM is never asked to calculate a number; it only rephrases
facts produced here.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..cricket_engine import ball_symbol, calculate_run_rate, format_overs
from ..models import Ball, Innings, Match, MatchState, Player, Prediction, User


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def serialize_ball(ball: Ball) -> dict[str, Any]:
    """Wire format used by REST /balls and WebSocket ball events."""
    return {
        "type": "ball",
        "match_id": ball.match_id,
        "seq": ball.seq,
        "cycle": ball.cycle,
        "innings": ball.innings,
        "over": ball.over_number,
        "ball": ball.ball_number,
        "runs": ball.runs,
        "is_wicket": bool(ball.is_wicket),
        "is_legal": bool(ball.is_legal),
        "score": ball.score,
        "wickets": ball.wickets,
        "overs": format_overs(ball.legal_balls_after),
        "commentary": ball.commentary,
        "commentary_source": ball.commentary_source,
        "commentary_status": ball.commentary_status,
        "batter": ball.batter,
        "bowler": ball.bowler,
        "striker": ball.striker,
        "non_striker": ball.non_striker,
        "batter_runs": ball.batter_runs,
        "extras": ball.extras,
        "extra_type": ball.extra_type,
        "wicket_type": ball.wicket_type,
        "over_complete": bool(ball.over_complete),
        "innings_complete": bool(ball.innings_complete),
        "match_complete": bool(ball.match_complete),
        "target": ball.target,
        "batting_team": ball.batting_team,
        "bowling_team": ball.bowling_team,
        "result_summary": ball.result_summary,
        "created_at": ball.created_at.isoformat() if ball.created_at else None,
    }


def serialize_prediction(prediction: Prediction) -> dict[str, Any]:
    return {
        "id": prediction.id,
        "match_id": prediction.match_id,
        "cycle": prediction.cycle,
        "innings": prediction.innings,
        "over": prediction.over_number,
        "bucket": prediction.bucket,
        "status": prediction.status,
        "points_awarded": prediction.points_awarded,
        "actual_bucket": prediction.actual_bucket,
        "actual_runs": prediction.actual_runs,
        "created_at": prediction.created_at.isoformat() if prediction.created_at else None,
        "scored_at": prediction.scored_at.isoformat() if prediction.scored_at else None,
    }


# ---------------------------------------------------------------------------
# Pure deterministic statistics (operate on Ball-like objects)
# ---------------------------------------------------------------------------
def _key(ball: Any, id_attr: str, name_attr: str) -> tuple:
    return (getattr(ball, id_attr), getattr(ball, name_attr))


def batting_stats(balls: Iterable[Any]) -> list[dict[str, Any]]:
    """Aggregate batting figures. Sorted by runs desc, then fewer balls, then name."""
    grouped: dict[tuple, dict[str, Any]] = {}
    for ball in balls:
        key = _key(ball, "batter_id", "batter")
        row = grouped.get(key)
        if row is None:
            row = {
                "player_id": ball.batter_id,
                "name": ball.batter,
                "team": ball.batting_team,
                "runs": 0,
                "balls": 0,
                "fours": 0,
                "sixes": 0,
                "innings": set(),
            }
            grouped[key] = row
        row["runs"] += ball.batter_runs
        if ball.extra_type != "wide":
            row["balls"] += 1  # wides are not balls faced; no-balls are
        if ball.batter_runs == 4:
            row["fours"] += 1
        if ball.batter_runs == 6:
            row["sixes"] += 1
        row["innings"].add(ball.innings)

    result = []
    for row in grouped.values():
        balls_faced = row["balls"]
        row["strike_rate"] = round(row["runs"] * 100 / balls_faced, 2) if balls_faced else 0.0
        row["innings"] = sorted(row["innings"])
        result.append(row)
    result.sort(key=lambda r: (-r["runs"], r["balls"], r["name"]))
    return result


def bowling_stats(balls: Iterable[Any]) -> list[dict[str, Any]]:
    """Aggregate bowling figures. Wickets exclude run outs. Sorted wickets desc, runs asc."""
    grouped: dict[tuple, dict[str, Any]] = {}
    for ball in balls:
        key = _key(ball, "bowler_id", "bowler")
        row = grouped.get(key)
        if row is None:
            row = {
                "player_id": ball.bowler_id,
                "name": ball.bowler,
                "team": ball.bowling_team,
                "wickets": 0,
                "runs_conceded": 0,
                "legal_balls": 0,
            }
            grouped[key] = row
        if ball.is_wicket and ball.wicket_type != "run out":
            row["wickets"] += 1
        conceded = ball.batter_runs + (1 if ball.extra_type in {"wide", "noball"} else 0)
        row["runs_conceded"] += conceded
        if ball.is_legal:
            row["legal_balls"] += 1

    result = []
    for row in grouped.values():
        legal = row["legal_balls"]
        row["overs"] = format_overs(legal)
        row["economy"] = round(row["runs_conceded"] * 6 / legal, 2) if legal else 0.0
        result.append(row)
    result.sort(key=lambda r: (-r["wickets"], r["runs_conceded"], r["name"]))
    return result


def over_summaries(balls: Iterable[Any]) -> list[dict[str, Any]]:
    """One row per over, in order, with runs, wickets and ball symbols."""
    overs: dict[tuple[int, int, int], dict[str, Any]] = {}
    for ball in balls:
        key = (ball.cycle, ball.innings, ball.over_number)
        row = overs.get(key)
        if row is None:
            row = {
                "cycle": ball.cycle,
                "innings": ball.innings,
                "over": ball.over_number,
                "runs": 0,
                "wickets": 0,
                "legal_balls": 0,
                "symbols": [],
            }
            overs[key] = row
        row["runs"] += ball.runs
        row["wickets"] += 1 if ball.is_wicket else 0
        row["legal_balls"] += 1 if ball.is_legal else 0
        row["symbols"].append(
            ball_symbol(ball.runs, ball.is_wicket, ball.extra_type, ball.batter_runs)
        )
    return list(overs.values())


def player_innings_figures(balls: Iterable[Any], batter_id: int | None, bowler_id: int | None) -> tuple[dict, dict]:
    """Batting figures for the striker/non-striker and bowling figures for the current bowler."""
    bat = {"runs": 0, "balls": 0, "fours": 0, "sixes": 0}
    bowl = {"wickets": 0, "runs_conceded": 0, "legal_balls": 0}
    for ball in balls:
        if batter_id is not None and ball.batter_id == batter_id:
            bat["runs"] += ball.batter_runs
            if ball.extra_type != "wide":
                bat["balls"] += 1
            if ball.batter_runs == 4:
                bat["fours"] += 1
            if ball.batter_runs == 6:
                bat["sixes"] += 1
        if bowler_id is not None and ball.bowler_id == bowler_id:
            if ball.is_wicket and ball.wicket_type != "run out":
                bowl["wickets"] += 1
            bowl["runs_conceded"] += ball.batter_runs + (
                1 if ball.extra_type in {"wide", "noball"} else 0
            )
            if ball.is_legal:
                bowl["legal_balls"] += 1
    bat["strike_rate"] = round(bat["runs"] * 100 / bat["balls"], 2) if bat["balls"] else 0.0
    bowl["overs"] = format_overs(bowl["legal_balls"])
    bowl["economy"] = (
        round(bowl["runs_conceded"] * 6 / bowl["legal_balls"], 2) if bowl["legal_balls"] else 0.0
    )
    return bat, bowl


# ---------------------------------------------------------------------------
# Database-backed queries
# ---------------------------------------------------------------------------
async def fetch_leaderboard(db: AsyncSession, match_id: str) -> list[dict[str, Any]]:
    """Users ordered by total points desc. Derived from persisted predictions."""
    total_points = func.coalesce(func.sum(Prediction.points_awarded), 0)
    prediction_count = func.count(Prediction.id)
    rows = (
        await db.execute(
            select(User.id, User.name, total_points.label("total_points"), prediction_count.label("predictions"))
            .join(Prediction, Prediction.user_id == User.id)
            .where(Prediction.match_id == match_id)
            .group_by(User.id, User.name)
            .order_by(total_points.desc(), prediction_count.desc(), User.name.asc())
        )
    ).all()
    leaderboard = []
    for index, row in enumerate(rows, start=1):
        leaderboard.append(
            {
                "rank": index,
                "user_id": row.id,
                "name": row.name,
                "total_points": int(row.total_points),
                "points": int(row.total_points),
                "predictions": int(row.predictions),
                "predictions_count": int(row.predictions),
            }
        )
    return leaderboard


async def build_match_summary(db: AsyncSession, match_id: str) -> dict[str, Any] | None:
    """Authoritative match snapshot used by REST, WS sync and WS match_status events."""
    match = await db.get(Match, match_id)
    if match is None:
        return None
    state = await db.get(MatchState, match_id)
    if state is None:
        return None

    players = list(
        (await db.scalars(select(Player).where(Player.match_id == match_id).order_by(Player.batting_order))).all()
    )
    home_lineup = sorted([p for p in players if p.team == match.team_home], key=lambda p: p.batting_order)
    away_lineup = sorted([p for p in players if p.team == match.team_away], key=lambda p: p.batting_order)

    if state.innings == 1:
        batting_team, bowling_team = match.team_home, match.team_away
        batting_lineup, bowling_lineup = home_lineup, away_lineup
    else:
        batting_team, bowling_team = match.team_away, match.team_home
        batting_lineup, bowling_lineup = away_lineup, home_lineup

    striker_player = batting_lineup[state.striker_pos] if state.striker_pos < len(batting_lineup) else None
    non_striker_player = (
        batting_lineup[state.non_striker_pos] if state.non_striker_pos < len(batting_lineup) else None
    )
    bowler_player = next((p for p in players if p.id == state.bowler_id), None)

    cycle_balls = list(
        (
            await db.scalars(
                select(Ball)
                .where(Ball.match_id == match_id, Ball.cycle == state.cycle)
                .order_by(Ball.seq.asc())
            )
        ).all()
    )
    innings_balls = [
        b for b in cycle_balls if b.innings == state.innings and b.cycle == state.cycle
    ]

    striker_fig, _ = player_innings_figures(
        innings_balls, striker_player.id if striker_player else None, None
    )
    non_striker_fig, _ = player_innings_figures(
        innings_balls, non_striker_player.id if non_striker_player else None, None
    )
    _, bowler_fig = player_innings_figures(
        innings_balls, None, bowler_player.id if bowler_player else None
    )

    bat_rows = batting_stats(cycle_balls)
    bowl_rows = bowling_stats(cycle_balls)
    all_overs = over_summaries(cycle_balls)
    recent_overs = []
    for over_row in all_overs[-4:]:
        active = (
            over_row["cycle"] == state.cycle
            and over_row["innings"] == state.innings
            and over_row["over"] == state.current_over
            and state.over_has_delivery
        )
        recent_overs.append(
            {
                "over": over_row["over"],
                "runs": over_row["runs"],
                "wickets": over_row["wickets"],
                "symbols": over_row["symbols"],
                "complete": not active and over_row["legal_balls"] >= 6,
                "in_progress": active,
            }
        )

    upcoming_over = state.current_over + 1 if state.over_has_delivery else state.current_over
    if upcoming_over > match.overs_per_innings:
        upcoming_over = None

    first_innings = None
    if state.innings == 2 and state.first_innings_runs is not None:
        first_innings = {
            "runs": state.first_innings_runs,
            "wickets": state.first_innings_wickets or 0,
            "overs": format_overs(state.first_innings_balls or 0),
        }

    chase = None
    if state.target is not None:
        chase = {
            "target": state.target,
            "runs_needed": max(state.target - state.runs, 0),
            "balls_remaining": max(match.overs_per_innings * 6 - state.legal_balls, 0),
        }

    def batter_obj(player: Player | None, figures: dict) -> dict | None:
        if player is None:
            return None
        return {"id": player.id, "name": player.name, **figures}

    def bowler_obj(player: Player | None, figures: dict) -> dict | None:
        if player is None:
            return None
        return {"id": player.id, "name": player.name, **figures}

    return {
        "id": match.id,
        "name": match.name,
        "team_home": match.team_home,
        "team_away": match.team_away,
        "teams": [match.team_home, match.team_away],
        "venue": match.venue,
        "match_info": match.match_info,
        "status": state.status,
        "current_innings": state.innings,
        "innings": state.innings,
        "cycle": state.cycle,
        "score": state.runs,
        "wickets": state.wickets,
        "score_display": f"{state.runs}/{state.wickets}",
        "overs": format_overs(state.legal_balls),
        "run_rate": calculate_run_rate(state.runs, state.legal_balls),
        "target": state.target,
        "chase": chase,
        "first_innings": first_innings,
        "last_result": state.last_result,
        "last_seq": state.last_seq,
        "overs_per_innings": match.overs_per_innings,
        "max_overs": match.overs_per_innings,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "striker": batter_obj(striker_player, striker_fig),
        "non_striker": batter_obj(non_striker_player, non_striker_fig),
        "bowler": bowler_obj(bowler_player, bowler_fig),
        "current_over": state.current_over,
        "balls_in_over": state.balls_in_over,
        "over_has_delivery": bool(state.over_has_delivery),
        "upcoming_over": upcoming_over,
        "predictions_open": upcoming_over is not None and state.status == "live",
        "stats": {
            "top_batter": bat_rows[0] if bat_rows else None,
            "top_bowler": bowl_rows[0] if bowl_rows else None,
            "fours": sum(1 for b in cycle_balls if b.batter_runs == 4),
            "sixes": sum(1 for b in cycle_balls if b.batter_runs == 6),
            "extras": sum(b.extras for b in cycle_balls),
            "recent_overs": recent_overs,
        },
    }


async def list_recent_chat(db: AsyncSession, match_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Latest chat messages in chronological order (used when a client joins)."""
    from ..models import ChatMessage

    rows = list(
        (
            await db.scalars(
                select(ChatMessage)
                .where(ChatMessage.match_id == match_id)
                .order_by(ChatMessage.id.desc())
                .limit(limit)
            )
        ).all()
    )
    rows.reverse()
    return [
        {
            "id": row.id,
            "match_id": row.match_id,
            "user_id": row.user_id,
            "user_name": row.user_name,
            "text": row.text,
            "moderation_mode": row.moderation_mode,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
