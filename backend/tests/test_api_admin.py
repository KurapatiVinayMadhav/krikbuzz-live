"""Admin manual simulation tests: auth, roles, validation and sequencing."""
import pytest

from conftest import admin_headers, bearer, signup

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_admin_can_simulate_manual_deliveries_with_monotonic_seq(client):
    headers = await admin_headers(client)

    four = await client.post(
        "/api/matches/demo/simulate", headers=headers, json={"runs": 4}
    )
    assert four.status_code == 200
    assert four.json()["seq"] == 1
    assert four.json()["runs"] == 4
    assert four.json()["is_legal"] is True
    assert four.json()["is_wicket"] is False
    assert four.json()["batter"] == "Arjun Rao"
    assert four.json()["bowler"] == "Aryan Kulkarni"
    assert four.json()["score"] == 4

    wide = await client.post(
        "/api/matches/demo/simulate", headers=headers, json={"extra_type": "wide"}
    )
    assert wide.status_code == 200
    wide_body = wide.json()
    assert wide_body["seq"] == 2
    assert wide_body["runs"] == 1
    assert wide_body["is_legal"] is False
    assert wide_body["extra_type"] == "wide"
    assert wide_body["overs"] == four.json()["overs"]  # legal-ball count did not advance
    assert wide_body["score"] == four.json()["score"] + 1

    noball_six = await client.post(
        "/api/matches/demo/simulate",
        headers=headers,
        json={"runs": 6, "extra_type": "noball"},
    )
    assert noball_six.status_code == 200
    nb = noball_six.json()
    assert nb["seq"] == 3
    assert nb["runs"] == 7 and nb["batter_runs"] == 6 and nb["extras"] == 1
    assert nb["is_legal"] is False
    assert nb["overs"] == four.json()["overs"]
    assert nb["score"] == wide_body["score"] + 7

    wicket = await client.post(
        "/api/matches/demo/simulate",
        headers=headers,
        json={"runs": 0, "is_wicket": True, "wicket_type": "caught"},
    )
    assert wicket.status_code == 200
    w = wicket.json()
    assert w["seq"] == 4
    assert w["is_wicket"] is True and w["wicket_type"] == "caught" and w["is_legal"] is True
    assert w["wickets"] == 1

    # Empty body -> server generates a realistic delivery through the same engine.
    generated = await client.post("/api/matches/demo/simulate", headers=headers)
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["seq"] == 5
    assert body["type"] == "ball"
    assert body["ball"]["seq"] == 5
    assert body["runs"] in {0, 1, 2, 3, 4, 5, 6, 7}  # no-ball totals include the extra run
    assert body["match"]["last_seq"] == 5

    balls = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
    assert [b["seq"] for b in balls] == [1, 2, 3, 4, 5]


async def test_manual_simulate_validates_payload(client):
    headers = await admin_headers(client)
    invalid_payloads = [
        {"runs": 5},
        {"runs": 7},
        {"runs": -1},
        {"extra_type": "wide", "runs": 1},
        {"extra_type": "beamer", "runs": 0},
        {"is_wicket": True},
        {"is_wicket": True, "wicket_type": "bowled", "extra_type": "noball"},
        {"wicket_type": "bowled"},
        {"is_wicket": True, "wicket_type": "obstructing"},
        {"runs": "four"},
    ]
    for payload in invalid_payloads:
        response = await client.post("/api/matches/demo/simulate", headers=headers, json=payload)
        assert response.status_code == 422, (payload, response.text)
    # Nothing was persisted by rejected requests.
    assert (await client.get("/api/matches/demo/balls?since=0")).json()["balls"] == []


async def test_admin_simulate_unknown_match_404(client):
    headers = await admin_headers(client)
    response = await client.post("/api/matches/nope/simulate", headers=headers, json={"runs": 4})
    assert response.status_code == 404


async def test_fan_and_anonymous_cannot_simulate(client):
    fan = await signup(client, "notadmin@example.com", "Not Admin")
    assert (
        await client.post("/api/matches/demo/simulate", headers=bearer(fan["token"]), json={"runs": 4})
    ).status_code == 403
    assert (await client.post("/api/matches/demo/simulate", json={"runs": 4})).status_code == 401
    assert (await client.post("/api/matches/demo/simulate", headers=bearer("fake.token.here"), json={"runs": 4})).status_code == 401
    assert (await client.get("/api/matches/demo/balls")).json()["balls"] == []
