"""Prediction submission, locking, scoring, leaderboard and concurrency tests."""
import asyncio

import pytest

from conftest import admin_headers, bearer, signup

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _predict(client, token, over, bucket, innings=1):
    return await client.post(
        "/api/matches/demo/predictions",
        headers=bearer(token),
        json={"innings": innings, "over": over, "bucket": bucket},
    )


async def _simulate_many(client, headers, runs_list):
    for runs in runs_list:
        response = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs})
        assert response.status_code == 200, response.text


async def test_prediction_requires_authentication(client):
    response = await client.post(
        "/api/matches/demo/predictions", json={"innings": 1, "over": 1, "bucket": "6-10"}
    )
    assert response.status_code == 401
    assert (await client.get("/api/matches/demo/predictions/me")).status_code == 401


async def test_prediction_validation_duplicate_and_future_overs(client):
    fan = await signup(client, "pred@example.com", "Predictor")
    token = fan["token"]

    first = await _predict(client, token, 1, "6-10")
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["innings"] == 1 and data["over"] == 1 and data["bucket"] == "6-10"
    assert data["cycle"] == 1 and data["status"] == "pending" and data["points_awarded"] == 0
    assert data["points_total"] == 0
    assert data["prediction"]["bucket"] == "6-10"

    duplicate = await _predict(client, token, 1, "0-5")
    assert duplicate.status_code == 409

    # A later, not-yet-started over in the current innings can be predicted in advance.
    ahead = await _predict(client, token, 2, "11+")
    assert ahead.status_code == 200

    assert (await _predict(client, token, 6, "0-5")).status_code == 422  # match only has 5 overs
    assert (await _predict(client, token, 0, "0-5")).status_code == 422
    assert (await _predict(client, token, 3, "12+")).status_code == 422
    assert (await _predict(client, token, 3, "6-10", innings=2)).status_code == 409
    assert (await _predict(client, "invalid-token", 3, "6-10")).status_code == 401

    missing = await _predict(client, token, 3, "6-10")
    # Over 3 is fine; now check a missing match using the same valid token elsewhere.
    assert missing.status_code == 200
    other = await client.post(
        "/api/matches/unknown/predictions",
        headers=bearer(token),
        json={"innings": 1, "over": 1, "bucket": "6-10"},
    )
    assert other.status_code == 404

    mine = await client.get("/api/matches/demo/predictions/me", headers=bearer(token))
    assert mine.status_code == 200
    body = mine.json()
    assert body["points_total"] == 0
    assert len(body["predictions"]) == 3
    assert [p["over"] for p in body["predictions"]] == [1, 2, 3]


async def test_prediction_lock_scoring_leaderboard_and_no_double_points(client):
    fan_a = await signup(client, "a@example.com", "Alpha Fan")
    fan_b = await signup(client, "b@example.com", "Beta Fan")
    a, b = fan_a["token"], fan_b["token"]
    headers = await admin_headers(client)

    assert (await _predict(client, a, 1, "6-10")).status_code == 200  # adjacent if over=4
    assert (await _predict(client, b, 1, "0-5")).status_code == 200  # exact if over=4
    assert (await _predict(client, a, 2, "11+")).status_code == 200  # exact if over=11

    # First delivery of over 1 (a four) starts the over: predictions for over 1 lock atomically.
    first_ball = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 4})
    assert first_ball.status_code == 200
    locked = await _predict(client, fan_a["token"], 1, "0-5")
    assert locked.status_code == 409
    assert "locked" in locked.json()["detail"].lower()

    # Over 1 finishes with 4 runs total (4,0,0,0,0,0).
    await _simulate_many(client, headers, [0, 0, 0, 0, 0])

    mine_a = (await client.get("/api/matches/demo/predictions/me", headers=bearer(a))).json()
    over1_a = next(p for p in mine_a["predictions"] if p["over"] == 1)
    assert over1_a["status"] == "scored"
    assert over1_a["points_awarded"] == 3
    assert over1_a["actual_bucket"] == "0-5" and over1_a["actual_runs"] == 4
    assert mine_a["points_total"] == 3
    over2_a = next(p for p in mine_a["predictions"] if p["over"] == 2)
    assert over2_a["status"] == "pending" and over2_a["points_awarded"] == 0

    board = (await client.get("/api/matches/demo/leaderboard")).json()
    assert [row["name"] for row in board] == ["Beta Fan", "Alpha Fan"]
    assert board[0]["total_points"] == 10 and board[1]["total_points"] == 3

    # A duplicate after scoring is still rejected and must not award points twice.
    assert (await _predict(client, a, 1, "0-5")).status_code == 409

    # Over 2: 6 + 4 + 1 + 0 + 0 + 0 = 11 -> bucket 11+ (Alpha exact = 10 more).
    await _simulate_many(client, headers, [6, 4, 1, 0, 0, 0])

    mine_a = (await client.get("/api/matches/demo/predictions/me", headers=bearer(a))).json()
    assert mine_a["points_total"] == 13
    assert all(p["status"] == "scored" for p in mine_a["predictions"])
    assert all(p["points_awarded"] in (3, 10) for p in mine_a["predictions"])

    board = (await client.get("/api/matches/demo/leaderboard")).json()
    assert [row["name"] for row in board] == ["Alpha Fan", "Beta Fan"]
    assert board[0]["total_points"] == 13 and board[0]["predictions"] == 2
    assert board[1]["total_points"] == 10 and board[1]["predictions"] == 1
    assert [row["rank"] for row in board] == [1, 2]


async def test_early_innings_end_scores_current_over_and_voids_future_predictions(client):
    fan = await signup(client, "void@example.com", "Void Fan")
    token = fan["token"]
    headers = await admin_headers(client)

    # Bowl two quiet overs first so the upcoming over is over 3.
    await _simulate_many(client, headers, [0] * 12)

    assert (await _predict(client, token, 4, "0-5")).status_code == 200
    assert (await _predict(client, token, 5, "11+")).status_code == 200
    assert (await _predict(client, token, 3, "0-5")).status_code == 200

    # Over 3: six wickets (6 legal balls) -> 6 down.
    for _ in range(6):
        response = await client.post(
            "/api/matches/demo/simulate",
            headers=headers,
            json={"runs": 0, "is_wicket": True, "wicket_type": "bowled"},
        )
        assert response.status_code == 200, response.text

    # Over 4: four more wickets -> all out after 4 legal balls, innings ends mid-over.
    for _ in range(4):
        response = await client.post(
            "/api/matches/demo/simulate",
            headers=headers,
            json={"runs": 0, "is_wicket": True, "wicket_type": "caught"},
        )
        assert response.status_code == 200, response.text
        last_ball = response.json()["ball"]

    assert last_ball["innings_complete"] is True
    assert last_ball["match_complete"] is False
    assert last_ball["wickets"] == 10
    assert last_ball["overs"] == "3.4"  # 2 full overs + 6 balls + 4 balls = 22 legal balls

    match = (await client.get("/api/matches/demo")).json()
    assert match["current_innings"] == 2
    assert match["target"] == 1  # first innings scored 0, so the chase target is 1
    assert match["score"] == 0 and match["overs"] == "0.0"
    assert match["upcoming_over"] == 1

    mine = (await client.get("/api/matches/demo/predictions/me", headers=bearer(token))).json()
    by_over = {p["over"]: p for p in mine["predictions"]}
    assert by_over[3]["status"] == "scored" and by_over[3]["actual_runs"] == 0
    assert by_over[4]["status"] == "scored" and by_over[4]["actual_runs"] == 0
    assert by_over[3]["points_awarded"] == 10 and by_over[4]["points_awarded"] == 10
    assert by_over[5]["status"] == "void" and by_over[5]["points_awarded"] == 0
    assert mine["points_total"] == 20

    # New innings accepts predictions for over 1 of innings 2.
    new_pred = await _predict(client, token, 1, "0-5", innings=2)
    assert new_pred.status_code == 200


async def test_concurrent_duplicate_predictions_only_one_succeeds(client):
    fan = await signup(client, "race@example.com", "Race Fan")
    token = fan["token"]

    responses = await asyncio.gather(
        *[_predict(client, token, 1, bucket) for bucket in ["0-5", "6-10", "11+", "0-5", "6-10", "11+", "0-5", "6-10"]]
    )
    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200] + [409] * 7

    board = (await client.get("/api/matches/demo/leaderboard")).json()
    race_rows = [row for row in board if row["name"] == "Race Fan"]
    assert len(race_rows) == 1
    assert race_rows[0]["predictions_count"] == 1

    mine = (await client.get("/api/matches/demo/predictions/me", headers=bearer(token))).json()
    assert len(mine["predictions"]) == 1
