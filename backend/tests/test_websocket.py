"""Real WebSocket integration tests against uvicorn: fan-out, replay ordering, commentary."""
import asyncio
import json
import time
from urllib.parse import urlencode

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.ai_service import LLMProvider
from app.main import app
from app.websocket_manager import ClientConnection, WebSocketManager
from conftest import admin_headers

pytestmark = pytest.mark.asyncio(loop_scope="session")


def ws_url(server, match_id="demo", since=None):
    params = {}
    if match_id is not None:
        params["matchId"] = match_id
    if since is not None:
        params["since"] = since
    return server["ws_url"] + "?" + urlencode(params)


async def recv_json(ws, timeout=5.0):
    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
    return json.loads(raw)


async def recv_until_ball(ws, seq, timeout=6.0):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"Timed out waiting for ball seq={seq}")
        message = await recv_json(ws, timeout=remaining)
        if message.get("type") == "ball" and message.get("seq") == seq:
            return message


async def wait_for_condition(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


async def test_sync_message_and_invalid_parameters(server, client):
    async with connect(ws_url(server, since=0)) as ws:
        first = await recv_json(ws)
        assert first["type"] == "sync"
        assert first["match_id"] == "demo"
        assert first["server_last_seq"] == 0 and first["high_water"] == 0
        assert first["state"]["id"] == "demo"
        assert first["state"]["score"] == 0

    for bad_since in ("-1", "abc", "1.5"):
        async with connect(ws_url(server, since=bad_since)) as ws:
            error = await recv_json(ws)
            assert error["type"] == "error"
            assert "since" in error["detail"].lower()
            with pytest.raises(ConnectionClosed) as excinfo:
                await ws.recv()
            assert getattr(ws, "close_code", None) == 1008 or getattr(excinfo.value, "code", None) == 1008

    async with connect(ws_url(server, match_id="missing")) as ws:
        error = await recv_json(ws)
        assert error["type"] == "error"
        with pytest.raises(ConnectionClosed) as excinfo:
            await ws.recv()
        assert excinfo.value.rcvd is not None and excinfo.value.rcvd.code == 4404

    no_match_id_url = server["ws_url"] + "?since=0"
    async with connect(no_match_id_url) as ws:
        error = await recv_json(ws)
        assert error["type"] == "error"
        with pytest.raises(ConnectionClosed):
            await ws.recv()


async def test_two_clients_both_receive_every_live_ball_quickly(server, client):
    headers = await admin_headers(client)
    ws_a = await connect(ws_url(server, since=0))
    ws_b = await connect(ws_url(server, since=0))
    try:
        assert (await recv_json(ws_a))["type"] == "sync"
        assert (await recv_json(ws_b))["type"] == "sync"

        started = time.monotonic()
        response = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 4})
        assert response.status_code == 200
        ball_a = await recv_until_ball(ws_a, 1)
        ball_b = await recv_until_ball(ws_b, 1)
        elapsed = time.monotonic() - started
        assert elapsed < 1.0, "Ball fan-out must arrive within one second"

        for ball in (ball_a, ball_b):
            assert ball["seq"] == 1
            assert ball["innings"] == 1
            assert ball["over"] == 1 and ball["ball"] == 1
            assert ball["runs"] == 4
            assert ball["is_wicket"] is False and ball["is_legal"] is True
            assert ball["score"] == 4 and ball["wickets"] == 0 and ball["overs"] == "0.1"
            assert ball["commentary"] is None  # AI commentary is never awaited before the ball event
            assert ball["batter"] == "Arjun Rao" and ball["bowler"] == "Aryan Kulkarni"

        # Disconnected clients are removed from the hub.
        assert await wait_for_condition(lambda: app.state.ws_manager.connection_count("demo") == 2)
    finally:
        await ws_a.close()
        await ws_b.close()

    assert await wait_for_condition(lambda: app.state.ws_manager.connection_count("demo") == 0, timeout=3.0)


async def test_live_ball_sequence_is_strictly_increasing_without_duplicates(server, client):
    headers = await admin_headers(client)
    async with connect(ws_url(server, since=0)) as ws:
        assert (await recv_json(ws))["type"] == "sync"
        for runs in (1, 2, 3, 4):
            response = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs})
            assert response.status_code == 200

        ball_seqs = []
        commentary_events = []
        deadline = time.monotonic() + 6.0
        while len(ball_seqs) < 4 and time.monotonic() < deadline:
            message = await recv_json(ws, timeout=deadline - time.monotonic())
            if message["type"] == "ball":
                ball_seqs.append(message["seq"])
            elif message["type"] == "commentary":
                commentary_events.append(message)
        assert ball_seqs == [1, 2, 3, 4]

        # Collect commentary events for a short window; they are separate and labelled.
        deadline = time.monotonic() + 1.5
        while len(commentary_events) < 4 and time.monotonic() < deadline:
            try:
                message = await recv_json(ws, timeout=deadline - time.monotonic())
            except asyncio.TimeoutError:
                break
            if message["type"] == "commentary":
                commentary_events.append(message)
        assert sorted(e["seq"] for e in commentary_events) == [1, 2, 3, 4]
        assert all(e["source"] == "fallback" for e in commentary_events)  # no LLM key in tests
        assert all(e["commentary"] for e in commentary_events)


async def test_reconnect_replays_only_missed_balls_in_order_before_live_events(server, client):
    headers = await admin_headers(client)

    # First connection sees ball 1, then drops.
    first_ws = await connect(ws_url(server, since=0))
    assert (await recv_json(first_ws))["type"] == "sync"
    assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 1})).status_code == 200
    assert (await recv_until_ball(first_ws, 1))["score"] == 1
    await first_ws.close()

    # Five more balls happen while the fan is offline (scores 1, 2, 3, 4, 6).
    for runs in (2, 3, 4, 6, 0):
        assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs})).status_code == 200

    # Reconnect with the last processed seq (1): expect sync + 2..6 ascending, then live ball 7.
    async with connect(ws_url(server, since=1)) as ws:
        sync = await recv_json(ws)
        assert sync["type"] == "sync"
        assert sync["high_water"] == 6 and sync["server_last_seq"] == 6
        assert sync["state"]["last_seq"] == 6

        replayed = []
        while len(replayed) < 5:
            message = await recv_json(ws, timeout=5.0)
            if message["type"] == "ball":
                replayed.append(message)
        assert [b["seq"] for b in replayed] == [2, 3, 4, 5, 6]
        assert [b["runs"] for b in replayed] == [2, 3, 4, 6, 0]
        assert [b["score"] for b in replayed] == [3, 6, 10, 16, 16]
        assert replayed[-1]["wickets"] == 0
        assert len({b["seq"] for b in replayed}) == 5

        live = await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 4})
        assert live.status_code == 200
        live_ball = await recv_until_ball(ws, 7)
        assert live_ball["seq"] == 7 and live_ball["score"] == 20

        # No duplicate ball events: check the next few messages contain no ball with seq <= 7.
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline:
            try:
                message = await recv_json(ws, timeout=deadline - time.monotonic())
            except asyncio.TimeoutError:
                break
            if message["type"] == "ball":
                assert message["seq"] > 7, f"Duplicate or replayed live ball: {message}"

    # A reconnect with a newer since gets only newer balls.
    async with connect(ws_url(server, since=5)) as ws:
        assert (await recv_json(ws))["type"] == "sync"
        messages = []
        while len(messages) < 2:
            message = await recv_json(ws, timeout=5.0)
            if message["type"] == "ball":
                messages.append(message)
        assert [m["seq"] for m in messages] == [6, 7]


async def test_live_ball_never_overtakes_replay_when_broadcast_during_catch_up(server, client):
    headers = await admin_headers(client)
    # 12 balls of history so replay takes long enough for live balls to be generated mid-replay.
    for _ in range(12):
        assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 1})).status_code == 200

    async with connect(ws_url(server, since=0)) as ws:
        sync = await recv_json(ws)
        assert sync["type"] == "sync" and sync["high_water"] == 12

        # Immediately trigger three more balls while history 1..12 is being sent.
        tasks = [
            asyncio.create_task(client.post("/api/matches/demo/simulate", headers=headers, json={"runs": runs}))
            for runs in (2, 3, 4)
        ]
        responses = await asyncio.gather(*tasks)
        assert all(r.status_code == 200 for r in responses)

        balls = []
        deadline = time.monotonic() + 10.0
        while len(balls) < 15 and time.monotonic() < deadline:
            message = await recv_json(ws, timeout=deadline - time.monotonic())
            if message["type"] == "ball":
                balls.append(message)

        seqs = [b["seq"] for b in balls]
        assert seqs == list(range(1, 16)), f"Replay/live ordering broken: {seqs}"
        assert len(set(seqs)) == len(seqs)
        # Every history ball precedes every ball generated after the high-water mark.
        assert all(balls[i]["seq"] < balls[i + 1]["seq"] for i in range(len(balls) - 1))
        assert balls[-1]["score"] == 12 + 9


class SlowCommentaryProvider(LLMProvider):
    name = "slow-fake"
    model = "slow-fake-model"

    def __init__(self, delay: float):
        self.delay = delay
        self.calls = 0

    async def generate(self, system_prompt, user_prompt, *, json_mode=False, max_tokens=120, temperature=0.4, timeout=12.0):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return "Arjun Rao finds the gap with a crisp, well-timed shot!"


async def test_slow_ai_commentary_never_blocks_ball_delivery(server, client):
    headers = await admin_headers(client)
    slow = SlowCommentaryProvider(delay=1.3)
    app.state.ai_service.provider = slow
    try:
        async with connect(ws_url(server, since=0)) as ws:
            assert (await recv_json(ws))["type"] == "sync"

            started = time.monotonic()
            assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 4})).status_code == 200
            first_ball = await recv_until_ball(ws, 1)
            first_ball_latency = time.monotonic() - started
            assert first_ball["commentary"] is None
            assert first_ball_latency < 1.0, f"Ball waited for AI: {first_ball_latency:.2f}s"

            started = time.monotonic()
            assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 6})).status_code == 200
            second_ball = await recv_until_ball(ws, 2)
            second_ball_latency = time.monotonic() - started
            assert second_ball_latency < 1.0, f"Second ball waited for AI: {second_ball_latency:.2f}s"
            assert second_ball["score"] == 10

            # Neither ball waited for the 1.3s LLM call: both were received before commentary for ball 1.
            assert first_ball_latency + second_ball_latency < 1.3

            # Commentary arrives later as separate events tied to the correct seq.
            commentaries = {}
            deadline = time.monotonic() + 6.0
            while len(commentaries) < 2 and time.monotonic() < deadline:
                message = await recv_json(ws, timeout=deadline - time.monotonic())
                if message["type"] == "commentary":
                    commentaries[message["seq"]] = message
            assert set(commentaries) == {1, 2}
            assert all(e["source"] == "llm" for e in commentaries.values())
            assert all(e["commentary"] for e in commentaries.values())
            assert slow.calls == 2
    finally:
        app.state.ai_service.provider = None


async def test_ball_event_carries_commentary_after_it_is_stored(client):
    headers = await admin_headers(client)
    assert (await client.post("/api/matches/demo/simulate", headers=headers, json={"runs": 0})).status_code == 200
    ball = None
    for _ in range(80):
        balls = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
        ball = balls[0]
        if ball["commentary"]:
            break
        await asyncio.sleep(0.05)
    assert ball is not None and ball["commentary"]
    assert ball["commentary_source"] == "fallback" and ball["commentary_status"] == "fallback"


class DummyWebSocket:
    def __init__(self):
        self.closed_with = None

    async def close(self, code=1000):
        self.closed_with = code


async def test_slow_client_queue_overflow_drops_only_that_client():
    manager = WebSocketManager(session_factory=None, client_queue_size=1)
    dummy = DummyWebSocket()
    conn = ClientConnection(
        websocket=dummy, match_id="demo", queue=asyncio.Queue(maxsize=1), last_sent_seq=0
    )
    manager.register(conn)
    assert manager.connection_count("demo") == 1
    manager.broadcast("demo", {"type": "ball", "seq": 1})
    manager.broadcast("demo", {"type": "ball", "seq": 2})  # queue full -> client dropped, no exception
    assert manager.connection_count("demo") == 0
    await asyncio.sleep(0.05)
    assert dummy.closed_with == 1013
