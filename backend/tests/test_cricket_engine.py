"""Pure unit tests for cricket rules and prediction points (no DB, no network)."""
import pytest

from app.cricket_engine import (
    DeliveryInput,
    InningsRuntime,
    apply_delivery,
    ball_symbol,
    bucket_for_runs,
    calculate_run_rate,
    format_overs,
    prediction_points,
)


def runtime(**overrides) -> InningsRuntime:
    base = dict(
        innings=1,
        cycle=1,
        runs=0,
        wickets=0,
        legal_balls=0,
        current_over=1,
        balls_in_over=0,
        over_has_delivery=False,
        striker_pos=0,
        non_striker_pos=1,
        next_batter_pos=2,
        target=None,
    )
    base.update(overrides)
    return InningsRuntime(**base)


# ---------------------------------------------------------------------------
# Formatting and run rate
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "balls,expected", [(0, "0.0"), (1, "0.1"), (5, "0.5"), (6, "1.0"), (20, "3.2"), (30, "5.0")]
)
def test_format_overs(balls, expected):
    assert format_overs(balls) == expected


def test_format_overs_rejects_negative():
    with pytest.raises(ValueError):
        format_overs(-1)


def test_run_rate_and_zero_division():
    assert calculate_run_rate(0, 0) == 0.0
    assert calculate_run_rate(42, 0) == 0.0
    assert calculate_run_rate(42, 20) == 12.6
    assert calculate_run_rate(1, 6) == 1.0
    assert calculate_run_rate(22, 8) == 16.5


# ---------------------------------------------------------------------------
# Prediction buckets and points
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("runs,bucket", [(0, "0-5"), (5, "0-5"), (6, "6-10"), (10, "6-10"), (11, "11+"), (30, "11+")])
def test_bucket_for_runs(runs, bucket):
    assert bucket_for_runs(runs) == bucket


def test_bucket_for_runs_rejects_negative():
    with pytest.raises(ValueError):
        bucket_for_runs(-1)


@pytest.mark.parametrize(
    "predicted,actual,points",
    [
        ("0-5", 0, 10),
        ("0-5", 5, 10),
        ("6-10", 6, 10),
        ("6-10", 10, 10),
        ("11+", 11, 10),
        ("11+", 25, 10),
        ("0-5", 6, 3),
        ("0-5", 10, 3),
        ("6-10", 0, 3),
        ("6-10", 11, 3),
        ("11+", 6, 3),
        ("11+", 10, 3),
        ("0-5", 11, 0),
        ("11+", 0, 0),
        ("11+", 5, 0),
    ],
)
def test_prediction_points(predicted, actual, points):
    assert prediction_points(predicted, actual) == points


def test_prediction_points_rejects_unknown_bucket():
    with pytest.raises(ValueError):
        prediction_points("12+", 12)


# ---------------------------------------------------------------------------
# Legal deliveries and strike rotation
# ---------------------------------------------------------------------------
def test_legal_four_does_not_change_strike():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=4))
    assert result.runs == 4
    assert result.batter_runs == 4
    assert result.extras == 0
    assert result.is_legal is True
    assert result.legal_balls == 1
    assert result.score == 4
    assert result.overs == "0.1"
    assert result.next_runtime.striker_pos == 0
    assert result.next_runtime.non_striker_pos == 1
    assert result.next_runtime.balls_in_over == 1
    assert result.next_runtime.over_has_delivery is True


def test_single_rotates_strike():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=1))
    assert result.strike_rotated is True
    assert result.next_runtime.striker_pos == 1
    assert result.next_runtime.non_striker_pos == 0


@pytest.mark.parametrize("runs", [0, 2, 4, 6])
def test_even_runs_keep_strike(runs):
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=runs))
    assert result.next_runtime.striker_pos == 0
    assert result.next_runtime.non_striker_pos == 1


def test_three_runs_rotate_strike():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=3))
    assert result.runs == 3
    assert result.next_runtime.striker_pos == 1


# ---------------------------------------------------------------------------
# Wides and no-balls (illegal deliveries)
# ---------------------------------------------------------------------------
def test_wide_adds_one_run_does_not_advance_ball_or_change_strike():
    result = apply_delivery(runtime(), DeliveryInput(extra_type="wide"))
    assert result.runs == 1
    assert result.extras == 1
    assert result.batter_runs == 0
    assert result.is_legal is False
    assert result.legal_balls == 0
    assert result.overs == "0.0"
    assert result.score == 1
    assert result.ball == 1
    assert result.next_runtime.balls_in_over == 0
    assert result.next_runtime.striker_pos == 0
    assert result.next_runtime.over_has_delivery is True
    assert result.over_complete is False


def test_wide_before_first_legal_ball_locks_over_but_keeps_zero_legal_balls():
    result = apply_delivery(runtime(), DeliveryInput(extra_type="wide"))
    nxt = result.next_runtime
    assert nxt.legal_balls == 0
    assert nxt.balls_in_over == 0
    assert nxt.current_over == 1
    assert nxt.over_has_delivery is True


def test_no_ball_adds_extra_and_bat_runs_without_advancing_legal_count():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=6, extra_type="noball"))
    assert result.runs == 7
    assert result.batter_runs == 6
    assert result.extras == 1
    assert result.is_legal is False
    assert result.legal_balls == 0
    assert result.score == 7
    assert result.next_runtime.balls_in_over == 0
    assert result.next_runtime.striker_pos == 0  # even bat runs


def test_no_ball_odd_bat_runs_rotate_strike():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=1, extra_type="noball"))
    assert result.runs == 2
    assert result.next_runtime.striker_pos == 1


def test_no_ball_zero_runs_keeps_strike():
    result = apply_delivery(runtime(), DeliveryInput(runs_off_bat=0, extra_type="noball"))
    assert result.runs == 1
    assert result.next_runtime.striker_pos == 0


def test_legal_balls_after_wide_use_same_ball_slot():
    r = runtime()
    for delivery in [DeliveryInput(extra_type="wide"), DeliveryInput(extra_type="wide"), DeliveryInput(runs_off_bat=1)]:
        result = apply_delivery(r, delivery)
        r = result.next_runtime
    assert result.legal_balls == 1
    assert result.overs == "0.1"
    assert result.score == 3
    assert r.balls_in_over == 1


# ---------------------------------------------------------------------------
# Over completion and end-of-over strike change
# ---------------------------------------------------------------------------
def test_six_legal_balls_complete_over_and_swap_strike():
    r = runtime(balls_in_over=5, legal_balls=5)
    result = apply_delivery(r, DeliveryInput(runs_off_bat=0))
    assert result.over_complete is True
    assert result.over == 1
    assert result.ball == 6
    assert result.overs == "1.0"
    assert result.innings_complete is False
    nxt = result.next_runtime
    assert nxt.current_over == 2
    assert nxt.balls_in_over == 0
    assert nxt.over_has_delivery is False
    # A dot ball on the last ball still changes ends.
    assert nxt.striker_pos == 1
    assert nxt.non_striker_pos == 0


def test_single_on_last_ball_of_over_swaps_twice_resulting_in_original_striker():
    r = runtime(balls_in_over=5, legal_balls=5)
    result = apply_delivery(r, DeliveryInput(runs_off_bat=1))
    assert result.over_complete is True
    nxt = result.next_runtime
    # Odd run swaps (1,0), end of over swaps again -> (0,1)
    assert nxt.striker_pos == 0
    assert nxt.non_striker_pos == 1
    assert nxt.current_over == 2


def test_illegal_delivery_does_not_complete_over():
    r = runtime(balls_in_over=5, legal_balls=5)
    result = apply_delivery(r, DeliveryInput(extra_type="wide"))
    assert result.over_complete is False
    assert result.next_runtime.current_over == 1
    assert result.next_runtime.balls_in_over == 5
    assert result.next_runtime.over_has_delivery is True


# ---------------------------------------------------------------------------
# Wickets
# ---------------------------------------------------------------------------
def test_wicket_increments_wickets_and_brings_new_batter_to_strike_end():
    result = apply_delivery(runtime(), DeliveryInput(is_wicket=True, wicket_type="bowled"))
    assert result.is_wicket is True
    assert result.runs == 0
    assert result.wickets == 1
    assert result.wicket_type == "bowled"
    nxt = result.next_runtime
    assert nxt.wickets == 1
    assert nxt.striker_pos == 2  # next batter in at the striker's end
    assert nxt.non_striker_pos == 1
    assert nxt.next_batter_pos == 3


def test_wicket_on_last_ball_new_batter_goes_to_non_striker_end_for_next_over():
    r = runtime(balls_in_over=5, legal_balls=5)
    result = apply_delivery(r, DeliveryInput(is_wicket=True, wicket_type="caught"))
    nxt = result.next_runtime
    assert result.over_complete is True
    assert nxt.striker_pos == 1  # surviving batter takes strike
    assert nxt.non_striker_pos == 2  # incoming batter at the other end
    assert nxt.current_over == 2


def test_ten_wickets_ends_innings_even_mid_over():
    r = runtime(wickets=9, legal_balls=7, balls_in_over=1, next_batter_pos=10)
    result = apply_delivery(r, DeliveryInput(is_wicket=True, wicket_type="lbw"))
    assert result.wickets == 10
    assert result.innings_complete is True
    assert result.over_complete is False


def test_wicket_with_runs_is_rejected_in_this_engine():
    with pytest.raises(ValueError):
        apply_delivery(runtime(), DeliveryInput(runs_off_bat=1, is_wicket=True, wicket_type="run out"))


def test_wicket_without_type_rejected():
    with pytest.raises(ValueError):
        apply_delivery(runtime(), DeliveryInput(is_wicket=True))


def test_wicket_on_illegal_delivery_rejected():
    with pytest.raises(ValueError):
        apply_delivery(runtime(), DeliveryInput(extra_type="noball", is_wicket=True, wicket_type="bowled"))


# ---------------------------------------------------------------------------
# Innings completion conditions
# ---------------------------------------------------------------------------
def test_thirty_legal_balls_complete_five_over_innings():
    r = runtime(legal_balls=29, current_over=5, balls_in_over=5)
    result = apply_delivery(r, DeliveryInput(runs_off_bat=1), max_overs=5)
    assert result.over_complete is True
    assert result.innings_complete is True
    assert result.overs == "5.0"
    assert result.score == 1


def test_target_reached_ends_innings_mid_over():
    r = runtime(innings=2, runs=16, legal_balls=7, current_over=2, balls_in_over=1, target=20)
    result = apply_delivery(r, DeliveryInput(runs_off_bat=4))
    assert result.score == 20
    assert result.innings_complete is True
    assert result.over_complete is False


def test_target_reached_on_no_ball_mid_over():
    r = runtime(innings=2, runs=18, legal_balls=7, current_over=2, balls_in_over=1, target=19)
    result = apply_delivery(r, DeliveryInput(runs_off_bat=0, extra_type="noball"))
    assert result.score == 19
    assert result.innings_complete is True
    assert result.is_legal is False


def test_runs_off_bat_validation():
    for bad in (5, 7, -1):
        with pytest.raises(ValueError):
            apply_delivery(runtime(), DeliveryInput(runs_off_bat=bad))
    with pytest.raises(ValueError):
        apply_delivery(runtime(), DeliveryInput(runs_off_bat=1, extra_type="wide"))


def test_ball_symbols():
    assert ball_symbol(4, False, None, 4) == "4"
    assert ball_symbol(6, False, None, 6) == "6"
    assert ball_symbol(0, True, None) == "W"
    assert ball_symbol(1, False, "wide") == "wd"
    assert ball_symbol(1, False, "noball", 0) == "nb"
    assert ball_symbol(5, False, "noball", 4) == "nb+4"
    assert ball_symbol(0, False, None) == "0"
