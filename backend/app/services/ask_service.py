"""Grounded "Ask the Match" pipeline.

question -> deterministic intent -> PostgreSQL deliveries -> verified facts ->
             short deterministic answer -> LLM rephrasing (optional) -> validation

The LLM never computes a statistic. It receives only the verified facts and
its answer is rejected (falling back to the deterministic wording) if it adds a
number that is not present in those facts or speculates about the future.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai_service import AIService
from ..cricket_engine import ball_symbol, calculate_run_rate, format_overs
from ..models import Ball, Match, MatchState, Player
from .stats_service import batting_stats, bowling_stats

REFUSAL = "I don't have enough match data to answer that reliably."
FUTURE_REFUSAL = "I can't predict future outcomes as fact. I only answer questions using stored match data."

FUTURE_RE = re.compile(
    r"\b(?:who will|who'll|who is going to|will .{0,40}\b(?:win|beat|score|take|hit|lift)\b|"
    r"going to win|gonna win|predict|prediction|final (?:result|score)|what will|"
    r"what's going to happen|next match|win the match|win today)\b",
    re.IGNORECASE,
)


def detect_intent(question: str) -> str:
    """Map a natural-language question to one supported, deterministic intent."""
    q = " ".join(question.lower().replace("\u2019", "'").split())
    if FUTURE_RE.search(q):
        return "future"
    if any(p in q for p in ("run rate", "run-rate", "runrate", "scoring rate", " rrr", " crr")):
        return "run_rate"
    if "last over" in q or "previous over" in q or "recent over" in q:
        return "last_over"
    if "six" in q or "maximum" in q:
        return "sixes"
    if "four" in q or "boundar" in q:
        return "fours"
    if any(p in q for p in ("top scorer", "top run scorer", "highest scorer", "most runs", "leading run", "top batter", "most run")):
        return "top_scorer"
    if any(p in q for p in ("most wicket", "top bowler", "top wicket", "leading wicket", "most wickets", "best bowler")):
        return "top_wickets"
    if any(p in q for p in ("which team is batting", "who is batting", "who's batting", "batting right now", "current batting team")):
        return "batting_team"
    if any(p in q for p in ("target", "runs needed", "runs are needed", "need to chase", "chase")):
        return "chase"
    if "extras" in q:
        return "extras"
    if any(p in q for p in ("current bowler", "who is bowling", "who's bowling", "who is bowling now")):
        return "current_bowler"
    if any(p in q for p in ("on strike", "who is batting now", "current batters", "who is at the crease")):
        return "current_batters"
    if any(
        p in q
        for p in (
            "current score",
            "score now",
            "what is the score",
            "what's the score",
            "whats the score",
            "scorecard",
            "match score",
            "the score",
            "score?",
        )
    ):
        return "current_score"
    return "unknown"


async def _load_context(db: AsyncSession, match_id: str) -> dict[str, Any] | None:
    match = await db.get(Match, match_id)
    state = await db.get(MatchState, match_id)
    if match is None or state is None:
        return None
    players = list((await db.scalars(select(Player).where(Player.match_id == match_id))).all())
    by_id = {p.id: p for p in players}
    if state.innings == 1:
        batting_team, bowling_team = match.team_home, match.team_away
    else:
        batting_team, bowling_team = match.team_away, match.team_home
    cycle_balls = list(
        (
            await db.scalars(
                select(Ball)
                .where(Ball.match_id == match_id, Ball.cycle == state.cycle)
                .order_by(Ball.seq.asc())
            )
        ).all()
    )
    innings_balls = [b for b in cycle_balls if b.innings == state.innings]
    return {
        "match": match,
        "state": state,
        "players_by_id": by_id,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "cycle_balls": cycle_balls,
        "innings_balls": innings_balls,
    }


def _striker_name(ctx: dict[str, Any]) -> str | None:
    state = ctx["state"]
    batting_team = ctx["batting_team"]
    lineup = sorted(
        (p for p in ctx["players_by_id"].values() if p.team == batting_team), key=lambda p: p.batting_order
    )
    if 0 <= state.striker_pos < len(lineup):
        return lineup[state.striker_pos].name
    return None


def _non_striker_name(ctx: dict[str, Any]) -> str | None:
    state = ctx["state"]
    batting_team = ctx["batting_team"]
    lineup = sorted(
        (p for p in ctx["players_by_id"].values() if p.team == batting_team), key=lambda p: p.batting_order
    )
    if 0 <= state.non_striker_pos < len(lineup):
        return lineup[state.non_striker_pos].name
    return None


def _bowler_name(ctx: dict[str, Any]) -> str | None:
    player = ctx["players_by_id"].get(ctx["state"].bowler_id)
    return player.name if player else None


async def _build_answer(intent: str, ctx: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Return (verified_facts, deterministic_answer)."""
    state: MatchState = ctx["state"]
    cycle_balls: list[Ball] = ctx["cycle_balls"]
    innings_balls: list[Ball] = ctx["innings_balls"]
    batting_team = ctx["batting_team"]
    bowling_team = ctx["bowling_team"]
    striker = _striker_name(ctx)
    non_striker = _non_striker_name(ctx)
    bowler = _bowler_name(ctx)

    if intent == "current_score":
        rr = calculate_run_rate(state.runs, state.legal_balls)
        overs = format_overs(state.legal_balls)
        facts: dict[str, Any] = {
            "batting_team": batting_team,
            "bowling_team": bowling_team,
            "innings": state.innings,
            "score": state.runs,
            "wickets": state.wickets,
            "overs": overs,
            "run_rate": rr,
            "striker": striker,
            "non_striker": non_striker,
        }
        answer = (
            f"{batting_team} are {state.runs}/{state.wickets} after {overs} overs "
            f"(run rate {rr:.2f}) in innings {state.innings} against {bowling_team}."
        )
        if state.target is not None:
            needed = max(state.target - state.runs, 0)
            remaining = max(ctx["match"].overs_per_innings * 6 - state.legal_balls, 0)
            facts.update({"target": state.target, "runs_needed": needed, "balls_remaining": remaining})
            answer += f" They need {needed} runs from {remaining} balls to reach the target of {state.target}."
        return facts, answer

    if intent == "top_scorer":
        rows = batting_stats(cycle_balls)
        if not rows:
            facts = {"innings": state.innings, "batters_with_balls_faced": 0}
            return facts, "No batter has faced a delivery yet in this match, so there is no top scorer."
        top = rows[0]
        facts = {
            "scope": "current match, both innings played so far",
            "top_scorer": {
                "name": top["name"],
                "team": top["team"],
                "runs": top["runs"],
                "balls": top["balls"],
                "fours": top["fours"],
                "sixes": top["sixes"],
                "strike_rate": top["strike_rate"],
            },
            "next_best": [{"name": r["name"], "runs": r["runs"]} for r in rows[1:3]],
        }
        answer = (
            f"{top['name']} ({top['team']}) is the top scorer in this match with {top['runs']} runs "
            f"from {top['balls']} balls."
        )
        return facts, answer

    if intent == "top_wickets":
        rows = bowling_stats(cycle_balls)
        total_wickets = sum(1 for b in cycle_balls if b.is_wicket)
        if not rows:
            facts = {"innings": state.innings, "wickets_taken_total": 0, "bowlers": []}
            return facts, "No deliveries have been bowled yet, so no bowler has taken a wicket."
        top = rows[0]
        facts = {
            "scope": "current match, both innings played so far",
            "top_bowler": {
                "name": top["name"],
                "team": top["team"],
                "wickets": top["wickets"],
                "runs_conceded": top["runs_conceded"],
                "overs": top["overs"],
                "economy": top["economy"],
            },
            "wickets_taken_total": total_wickets,
        }
        if top["wickets"] == 0:
            answer = "No wickets have been taken yet in this match."
        else:
            answer = (
                f"{top['name']} ({top['team']}) has taken the most wickets: {top['wickets']} "
                f"wicket(s), conceding {top['runs_conceded']} runs from {top['overs']} overs."
            )
        return facts, answer

    if intent == "sixes":
        six_balls = [b for b in cycle_balls if b.batter_runs == 6]
        hitters = [
            {"name": row["name"], "team": row["team"], "sixes": row["sixes"]}
            for row in batting_stats(cycle_balls)
            if row["sixes"] > 0
        ]
        hitters.sort(key=lambda r: (-r["sixes"], r["name"]))
        facts = {"scope": "current match, both innings played so far", "sixes": len(six_balls), "hitters": hitters}
        answer = f"{len(six_balls)} six(es) have been hit in this match so far."
        if hitters:
            answer += f" {hitters[0]['name']} leads with {hitters[0]['sixes']}."
        return facts, answer

    if intent == "fours":
        four_balls = [b for b in cycle_balls if b.batter_runs == 4]
        hitters = [
            {"name": row["name"], "team": row["team"], "fours": row["fours"]}
            for row in batting_stats(cycle_balls)
            if row["fours"] > 0
        ]
        hitters.sort(key=lambda r: (-r["fours"], r["name"]))
        facts = {"scope": "current match, both innings played so far", "fours": len(four_balls), "hitters": hitters}
        answer = f"{len(four_balls)} four(s) have been hit in this match so far."
        if hitters:
            answer += f" {hitters[0]['name']} leads with {hitters[0]['fours']}."
        return facts, answer

    if intent == "run_rate":
        rr = calculate_run_rate(state.runs, state.legal_balls)
        facts = {
            "batting_team": batting_team,
            "innings": state.innings,
            "runs": state.runs,
            "legal_balls": state.legal_balls,
            "overs": format_overs(state.legal_balls),
            "run_rate": rr,
        }
        answer = (
            f"{batting_team}'s current run rate is {rr:.2f} runs per over "
            f"({state.runs} runs from {format_overs(state.legal_balls)} overs)."
        )
        return facts, answer

    if intent == "last_over":
        if not innings_balls:
            facts = {"innings": state.innings, "deliveries_bowled": 0}
            return facts, "No deliveries have been bowled in this innings yet, so there is no last over to describe."
        last_over = max(b.over_number for b in innings_balls)
        over_balls = [b for b in innings_balls if b.over_number == last_over]
        over_runs = sum(b.runs for b in over_balls)
        over_wickets = sum(1 for b in over_balls if b.is_wicket)
        in_progress = (
            state.current_over == last_over
            and state.over_has_delivery
            and over_balls[-1].cycle == state.cycle
            and over_balls[-1].innings == state.innings
        )
        symbols = [ball_symbol(b.runs, b.is_wicket, b.extra_type, b.batter_runs) for b in over_balls]
        facts = {
            "innings": over_balls[-1].innings,
            "over": last_over,
            "runs": over_runs,
            "wickets": over_wickets,
            "in_progress": in_progress,
            "symbols": symbols,
            "deliveries": [
                {
                    "ball": b.ball_number,
                    "batter": b.batter,
                    "bowler": b.bowler,
                    "runs": b.runs,
                    "is_wicket": b.is_wicket,
                    "extra_type": b.extra_type,
                }
                for b in over_balls
            ],
        }
        label = f"Over {last_over}" + (" (in progress)" if in_progress else "")
        answer = f"{label}: {' '.join(symbols)} — {over_runs} runs and {over_wickets} wicket(s)."
        return facts, answer

    if intent == "batting_team":
        facts = {
            "batting_team": batting_team,
            "bowling_team": bowling_team,
            "innings": state.innings,
            "striker": striker,
            "non_striker": non_striker,
            "bowler": bowler,
        }
        answer = (
            f"{batting_team} are batting in innings {state.innings} against {bowling_team}. "
            f"{striker} is on strike with {non_striker} at the other end."
        )
        return facts, answer

    if intent == "chase":
        if state.target is None:
            facts = {"innings": state.innings, "target": None, "first_innings_runs": state.first_innings_runs}
            return (
                facts,
                f"There is no chase yet: {batting_team} are batting first in innings {state.innings}.",
            )
        needed = max(state.target - state.runs, 0)
        remaining = max(ctx["match"].overs_per_innings * 6 - state.legal_balls, 0)
        facts = {
            "batting_team": batting_team,
            "score": state.runs,
            "wickets": state.wickets,
            "overs": format_overs(state.legal_balls),
            "target": state.target,
            "runs_needed": needed,
            "balls_remaining": remaining,
        }
        answer = (
            f"{batting_team} are {state.runs}/{state.wickets} chasing {state.target}. "
            f"They need {needed} runs from {remaining} balls."
        )
        return facts, answer

    if intent == "extras":
        extras = sum(b.extras for b in cycle_balls)
        facts = {"scope": "current match, both innings played so far", "extras": extras}
        return facts, f"{extras} extra run(s) have been conceded in this match so far."

    if intent == "current_bowler":
        facts = {"bowler": bowler, "bowling_team": bowling_team, "over": state.current_over}
        if bowler is None:
            return facts, "There is no bowler recorded for the current over yet."
        return facts, f"{bowler} of {bowling_team} is bowling over {state.current_over}."

    if intent == "current_batters":
        facts = {"striker": striker, "non_striker": non_striker, "batting_team": batting_team}
        if striker is None or non_striker is None:
            return facts, "The current batters are not available yet."
        return facts, f"{striker} is on strike and {non_striker} is at the other end for {batting_team}."

    raise ValueError(f"Unsupported intent: {intent}")


async def ask_match(
    db: AsyncSession, match_id: str, question: str, ai_service: AIService
) -> dict[str, Any]:
    """Answer a question from stored data. Returns answer, source and intent."""
    intent = detect_intent(question)
    if intent == "future":
        return {
            "answer": FUTURE_REFUSAL,
            "source": "deterministic_refusal",
            "intent": intent,
            "grounded": False,
        }
    if intent == "unknown":
        return {
            "answer": REFUSAL,
            "source": "deterministic_refusal",
            "intent": intent,
            "grounded": False,
        }

    ctx = await _load_context(db, match_id)
    if ctx is None:
        raise LookupError("Match not found")
    facts, fallback_answer = await _build_answer(intent, ctx)
    answer, source = await ai_service.format_grounded_answer(question, facts, fallback_answer)
    return {"answer": answer, "source": source, "intent": intent, "grounded": True}
