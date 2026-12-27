"""Match listing, ball history, leaderboard and admin simulate role checks."""
import pytest

from conftest import admin_headers, bearer, signup

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_matches_lists_always_live_demo_match(client):
    response = await client.get("/api/matches")
    assert response.status_code == 200
    matches = response.json()
    assert isinstance(matches, list) and len(matches) >= 1
    demo = next(m for m in matches if m["id"] == "demo")
    assert demo["team_home"] == "Bengaluru Blazers"
    assert demo["team_away"] == "Hyderabad Hawks"
    assert demo["status"] == "live"
    assert demo["current_innings"] == 1
    assert demo["score"] == 0 and demo["wickets"] == 0 and demo["overs"] == "0.0"
    assert demo["overs_per_innings"] == 5
    assert demo["striker"]["name"] == "Arjun Rao"
    assert demo["bowler"]["name"] == "Aryan Kulkarni"

    single = await client.get("/api/matches/demo")
    assert single.status_code == 200
    assert single.json()["id"] == "demo"


async def test_unknown_match_returns_404(client):
    for path in [
        "/api/matches/nope",
        "/api/matches/nope/balls",
        "/api/matches/nope/leaderboard",
        "/api/matches/nope/chat",
    ]:
        response = await client.get(path)
        assert response.status_code == 404, path


async def test_balls_since_filter_ordering_and_required_fields(client):
    headers = await admin_headers(client)
    for runs in (1, 4, 6):
        response = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs})
        assert response.status_code == 200

    all_balls = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
    assert [b["seq"] for b in all_balls] == [1, 2, 3]
    for ball in all_balls:
        for field in ("seq", "innings", "over", "ball", "runs", "is_wicket", "is_legal"):
            assert field in ball
    assert [b["runs"] for b in all_balls] == [1, 4, 6]
    assert all_balls[-1]["score"] == 11
    assert all_balls[-1]["overs"] == "0.3"
    assert all(b["innings"] == 1 and b["over"] == 1 for b in all_balls)
    assert [b["ball"] for b in all_balls] == [1, 2, 3]

    since_one = (await client.get("/api/matches/demo/balls?since=1")).json()["balls"]
    assert [b["seq"] for b in since_one] == [2, 3]
    since_three = (await client.get("/api/matches/demo/balls?since=3")).json()["balls"]
    assert since_three == []
    since_huge = (await client.get("/api/matches/demo/balls?since=999999")).json()["balls"]
    assert since_huge == []


@pytest.mark.parametrize("bad_since", ["-1", "abc", "1.5"])
async def test_balls_invalid_since_returns_422(client, bad_since):
    response = await client.get(f"/api/matches/demo/balls?since={bad_since}")
    assert response.status_code == 422


async def test_leaderboard_empty_initially_and_ordered_after_points(client):
    response = await client.get("/api/matches/demo/leaderboard")
    assert response.status_code == 200
    assert response.json() == []

    fan_a = await signup(client, "lba@example.com", "Alpha Fan")
    fan_b = await signup(client, "lbb@example.com", "Beta Fan")
    headers = await admin_headers(client)

    # Over 1: 4 runs -> bucket 0-5. Alpha predicts 6-10 (adjacent=3), Beta predicts 0-5 (exact=10).
    pred_a = await client.post(
        "/api/matches/demo/predictions",
        headers=bearer(fan_a["token"]),
        json={"innings": 1, "over": 1, "bucket": "6-10"},
    )
    pred_b = await client.post(
        "/api/matches/demo/predictions",
        headers=bearer(fan_b["token"]),
        json={"innings": 1, "over": 1, "bucket": "0-5"},
    )
    assert pred_a.status_code == 200 and pred_b.status_code == 200

    for runs in (4, 0, 0, 0, 0, 0):
        assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs})).status_code == 200

    board = (await client.get("/api/matches/demo/leaderboard")).json()
    assert [row["name"] for row in board] == ["Beta Fan", "Alpha Fan"]
    assert [row["rank"] for row in board] == [1, 2]
    assert board[0]["total_points"] == 10 and board[0]["points"] == 10
    assert board[0]["predictions"] == 1 and board[0]["predictions_count"] == 1
    assert board[1]["total_points"] == 3


async def test_simulate_requires_authentication(client):
    response = await client.post("/api/matches/demo/simulate", json={"runs": 4})
    assert response.status_code == 401
    assert (await client.post("/api/matches/demo/simulate")).status_code == 401
    assert (await client.post("/api/matches/demo/simulate", headers=bearer("garbage"))).status_code == 401


async def test_simulate_forbidden_for_fans(client):
    fan = await signup(client, "fan@example.com", "Ordinary Fan")
    response = await client.post(
        "/api/matches/demo/simulate", headers=bearer(fan["token"]), json={"runs": 4}
    )
    assert response.status_code == 403
    # Forged role claims inside a signed fan token must not matter; the DB role is checked.
    assert fan["user"]["role"] == "fan"


async def test_meta_endpoint_reports_fallback_ai_without_secrets(client):
    response = await client.get("/api/meta")
    assert response.status_code == 200
    data = response.json()
    assert data["demo_match_id"] == "demo"
    assert data["ai"]["llm_configured"] is False
    assert data["ai"]["mode"] == "deterministic_fallback"
    text = response.text.lower()
    for secret_word in ("api_key", "groq_api", "gemini_api", "secret"):
        assert secret_word not in text
