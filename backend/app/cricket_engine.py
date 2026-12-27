"""Pure cricket rules and prediction scoring.

Nothing in this module touches the database or the network, so every rule can
be unit-tested in isolation. Database code loads a MatchState row into an
InningsRuntime, calls apply_delivery(), and persists the returned values.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

BUCKETS: tuple[str, str, str] = ("0-5", "6-10", "11+")
ALLOWED_RUNS_OFF_BAT = frozenset({0, 1, 2, 3, 4, 6})
EXTRA_TYPES = frozenset({"wide", "noball"})
WICKET_TYPES = frozenset({"bowled", "caught", "lbw", "stumped", "run out"})
BUCKET_INDEX = {bucket: index for index, bucket in enumerate(BUCKETS)}

EXACT_BUCKET_POINTS = 10
ADJACENT_BUCKET_POINTS = 3


def format_overs(legal_balls: int) -> str:
    """Cricket notation: 20 legal balls -> '3.2' (3 completed overs + 2 balls)."""
    if legal_balls < 0:
        raise ValueError("legal_balls cannot be negative")
    return f"{legal_balls // 6}.{legal_balls % 6}"


def calculate_run_rate(runs: int, legal_balls: int) -> float:
    """Runs per over. Returns 0.0 before the first legal ball (no division by zero)."""
    if legal_balls <= 0:
        return 0.0
    return round(runs * 6 / legal_balls, 2)


def bucket_for_runs(runs: int) -> str:
    """Map total runs in an over to its prediction bucket."""
    if runs < 0:
        raise ValueError("runs cannot be negative")
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def prediction_points(predicted_bucket: str, actual_runs: int) -> int:
    """10 points for an exact bucket, 3 for an adjacent bucket, otherwise 0."""
    if predicted_bucket not in BUCKET_INDEX:
        raise ValueError(f"Unknown prediction bucket: {predicted_bucket}")
    actual_bucket = bucket_for_runs(actual_runs)
    distance = abs(BUCKET_INDEX[predicted_bucket] - BUCKET_INDEX[actual_bucket])
    if distance == 0:
        return EXACT_BUCKET_POINTS
    if distance == 1:
        return ADJACENT_BUCKET_POINTS
    return 0


def ball_symbol(total_runs: int, is_wicket: bool, extra_type: str | None, batter_runs: int = 0) -> str:
    """Short label for recent-ball chips and over summaries."""
    if is_wicket:
        return "W"
    if extra_type == "wide":
        return "wd"
    if extra_type == "noball":
        return "nb" if batter_runs == 0 else f"nb+{batter_runs}"
    return str(total_runs)


@dataclass(frozen=True)
class DeliveryInput:
    runs_off_bat: int = 0
    extra_type: str | None = None  # None | "wide" | "noball"
    is_wicket: bool = False
    wicket_type: str | None = None

    def validated(self) -> "DeliveryInput":
        if self.extra_type is not None and self.extra_type not in EXTRA_TYPES:
            raise ValueError("extra_type must be 'wide', 'noball' or None")
        if self.runs_off_bat not in ALLOWED_RUNS_OFF_BAT:
            raise ValueError("runs_off_bat must be one of 0, 1, 2, 3, 4, 6")
        if self.extra_type == "wide" and self.runs_off_bat != 0:
            raise ValueError("A wide cannot have runs off the bat")
        if self.is_wicket:
            if self.extra_type is not None:
                raise ValueError("Wickets are only supported on legal deliveries")
            if self.runs_off_bat != 0:
                raise ValueError("Wickets with runs off the bat are not supported")
            if self.wicket_type not in WICKET_TYPES:
                raise ValueError("A valid wicket_type is required when is_wicket is true")
        elif self.wicket_type is not None:
            raise ValueError("wicket_type requires is_wicket=true")
        return self


@dataclass
class InningsRuntime:
    """Mutable-by-replacement snapshot of the current innings."""

    innings: int
    cycle: int
    runs: int
    wickets: int
    legal_balls: int
    current_over: int
    balls_in_over: int
    over_has_delivery: bool
    striker_pos: int
    non_striker_pos: int
    next_batter_pos: int
    target: int | None = None


@dataclass(frozen=True)
class DeliveryApplication:
    """Result of applying one delivery. The caller persists fields and replaces its runtime."""

    # Delivery fields
    over: int
    ball: int
    batter_runs: int
    extras: int
    extra_type: str | None
    runs: int
    is_legal: bool
    is_wicket: bool
    wicket_type: str | None
    # Scoreboard snapshots after this delivery
    score: int
    wickets: int
    legal_balls: int
    overs: str
    over_complete: bool
    innings_complete: bool
    # Next runtime
    next_runtime: InningsRuntime
    strike_rotated: bool


def apply_delivery(
    runtime: InningsRuntime,
    delivery: DeliveryInput,
    *,
    batting_size: int = 11,
    max_overs: int = 5,
) -> DeliveryApplication:
    """Apply one delivery according to simplified but realistic cricket rules.

    Rules implemented:
    - Legal balls advance the over; wides and no-balls do not.
    - A wide adds one extra run, no-ball adds one extra run plus any bat runs.
    - Odd runs off the bat swap strike (also on a no-ball); wides never change strike.
    - End of an over swaps strike again (batters change ends).
    - A wicket brings the next batter in at the striker's end (if one is available).
    - An innings ends after max_overs*6 legal balls, when 10 batters are out,
      or when the chasing side reaches its target.
    """
    d = delivery.validated()
    if runtime.innings not in (1, 2):
        raise ValueError("innings must be 1 or 2")

    is_legal = d.extra_type is None
    extras = 1 if d.extra_type is not None else 0
    batter_runs = 0 if d.extra_type == "wide" else d.runs_off_bat
    runs = batter_runs + extras

    over = runtime.current_over
    ball = runtime.balls_in_over + 1

    new_runs = runtime.runs + runs
    new_wickets = runtime.wickets + (1 if d.is_wicket else 0)
    new_legal_balls = runtime.legal_balls + (1 if is_legal else 0)
    balls_in_over = runtime.balls_in_over + (1 if is_legal else 0)

    striker = runtime.striker_pos
    non_striker = runtime.non_striker_pos
    next_batter = runtime.next_batter_pos
    strike_rotated = False

    # Strike changes on odd runs off the bat (not for wides, which have no bat runs).
    if d.extra_type != "wide" and batter_runs % 2 == 1:
        striker, non_striker = non_striker, striker
        strike_rotated = True

    # A dismissed batter is replaced at the striker's end by the next in the order.
    if d.is_wicket and next_batter < batting_size:
        striker = next_batter
        next_batter += 1

    over_complete = is_legal and balls_in_over == 6
    innings_complete = (
        new_legal_balls >= max_overs * 6
        or new_wickets >= batting_size - 1
        or (runtime.target is not None and new_runs >= runtime.target)
    )

    current_over = over
    over_has_delivery = True
    if innings_complete:
        # Innings ends immediately; the caller finalises the current over's prediction.
        pass
    elif over_complete:
        # Batters change ends for the next over.
        striker, non_striker = non_striker, striker
        current_over = over + 1
        balls_in_over = 0
        over_has_delivery = False

    next_runtime = replace(
        runtime,
        runs=new_runs,
        wickets=new_wickets,
        legal_balls=new_legal_balls,
        current_over=current_over,
        balls_in_over=balls_in_over,
        over_has_delivery=over_has_delivery,
        striker_pos=striker,
        non_striker_pos=non_striker,
        next_batter_pos=next_batter,
    )

    return DeliveryApplication(
        over=over,
        ball=ball,
        batter_runs=batter_runs,
        extras=extras,
        extra_type=d.extra_type,
        runs=runs,
        is_legal=is_legal,
        is_wicket=d.is_wicket,
        wicket_type=d.wicket_type if d.is_wicket else None,
        score=new_runs,
        wickets=new_wickets,
        legal_balls=new_legal_balls,
        overs=format_overs(new_legal_balls),
        over_complete=over_complete,
        innings_complete=innings_complete,
        next_runtime=next_runtime,
        strike_rotated=strike_rotated,
    )
