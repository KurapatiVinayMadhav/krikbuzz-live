"""Fan chat API tests: validation, moderation, persistence, rate limiting."""
import json

import pytest
from sqlalchemy import func, select

from app.ai_service import LLMProvider
from app.database import AsyncSessionLocal
from app.main import app
from app.models import ChatMessage
from conftest import bearer, signup

pytestmark = pytest.mark.asyncio(loop_scope="session")


class FakeModerationProvider(LLMProvider):
    name = "fake"
    model = "fake-moderation"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def generate(self, system_prompt, user_prompt, *, json_mode=False, max_tokens=120, temperature=0.4, timeout=12.0):
        self.calls.append((system_prompt, user_prompt, json_mode))
        return self.responses.pop(0)


async def _chat(client, token, text):
    return await client.post("/api/matches/demo/chat", headers=bearer(token), json={"text": text})


async def _chat_count():
    async with AsyncSessionLocal() as db:
        return int(await db.scalar(select(func.count(ChatMessage.id))) or 0)


async def test_chat_requires_authentication(client):
    response = await client.post("/api/matches/demo/chat", json={"text": "Great shot!"})
    assert response.status_code == 401
    assert (await client.post("/api/matches/demo/chat", headers=bearer("bad"), json={"text": "Hello"})).status_code == 401


async def test_chat_rejects_invalid_content_and_unknown_match(client):
    fan = await signup(client, "chat@example.com", "Chat Fan")
    token = fan["token"]
    assert (await _chat(client, token, "")).status_code == 422
    assert (await _chat(client, token, "     ")).status_code == 422
    assert (await _chat(client, token, "x" * 281)).status_code == 422
    assert (await _chat(client, token, "x" * 280)).status_code == 200
    other = await client.post("/api/matches/missing/chat", headers=bearer(token), json={"text": "Hello"})
    assert other.status_code == 404


async def test_chat_message_is_persisted_returned_and_listed(client):
    fan = await signup(client, "hello@example.com", "Hello Fan")
    token = fan["token"]
    response = await _chat(client, token, "  Great shot!  ")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["text"] == "Great shot!"
    assert data["user_name"] == "Hello Fan"
    assert data["user_id"] == fan["user"]["id"]
    assert data["message"]["id"] == data["id"]
    assert data["moderation_mode"] == "fallback"  # deterministic rules, honestly labelled
    assert isinstance(data["id"], int) and data["created_at"]

    history = await client.get("/api/matches/demo/chat")
    assert history.status_code == 200
    messages = history.json()["messages"]
    assert len(messages) == 1
    assert messages[0]["text"] == "Great shot!"
    assert await _chat_count() == 1


async def test_xss_payload_is_stored_as_plain_text_not_html(client):
    fan = await signup(client, "xss@example.com", "XSS Fan")
    token = fan["token"]
    payload = '<script>alert("xss")</script> <img src=x onerror=alert(1)> Great shot!'
    response = await _chat(client, token, payload)
    assert response.status_code == 200
    # Storage is raw text; the React client renders it through text nodes (never dangerouslySetInnerHTML).
    assert response.json()["text"] == payload
    assert response.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize(
    "abusive",
    [
        "You are a fucking idiot",
        "I will kill you",
        "kill yourself loser",
        "you are a worthless clown",
        "shut your mouth",
    ],
)
async def test_abusive_chat_returns_422_and_is_not_persisted(client, abusive):
    fan = await signup(client, "mod@example.com", "Moderated Fan")
    token = fan["token"]
    response = await _chat(client, token, abusive)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "blocked by moderation" in detail.lower()
    assert abusive.lower() not in detail.lower()  # do not echo abusive content
    assert await _chat_count() == 0
    history = (await client.get("/api/matches/demo/chat")).json()["messages"]
    assert history == []
    assert (await client.get("/api/matches/demo/leaderboard")).json() == []


async def test_normal_cricket_banter_is_allowed(client):
    fan = await signup(client, "banter@example.com", "Banter Fan")
    token = fan["token"]
    for text in [
        "What a poor shot by Arjun Rao!",
        "The umpire had a shocker there.",
        "Brilliant catch, Hawks are on top now.",
    ]:
        response = await _chat(client, token, text)
        assert response.status_code == 200, (text, response.text)
    assert await _chat_count() == 3


async def test_rate_limit_five_messages_per_ten_seconds(client):
    fan = await signup(client, "fast@example.com", "Fast Fan")
    other = await signup(client, "slow@example.com", "Other Fan")
    token = fan["token"]
    for i in range(5):
        response = await _chat(client, token, f"Message number {i + 1}")
        assert response.status_code == 200, response.text
    limited = await _chat(client, token, "One message too many")
    assert limited.status_code == 429
    assert limited.headers.get("retry-after") == "10"
    assert "rate limit" in limited.json()["detail"].lower()
    assert await _chat_count() == 5

    # Rate limit is per user, not global.
    assert (await _chat(client, other["token"], "Different fan can still chat")).status_code == 200
    assert await _chat_count() == 6


async def test_blocked_attempts_do_not_consume_rate_limit(client):
    fan = await signup(client, "mixed@example.com", "Mixed Fan")
    token = fan["token"]
    for i in range(4):
        assert (await _chat(client, token, f"Good message {i + 1}")).status_code == 200
    assert (await _chat(client, token, "You are a fucking idiot")).status_code == 422
    assert (await _chat(client, token, "Fifth good message")).status_code == 200
    assert (await _chat(client, token, "Now over the limit")).status_code == 429
    assert await _chat_count() == 5


async def test_llm_moderation_path_and_mode_label(client):
    fan = await signup(client, "llmmod@example.com", "LLM Mod Fan")
    token = fan["token"]
    provider = FakeModerationProvider(
        [
            json.dumps({"allowed": True, "reason": "cricket banter"}),
            json.dumps({"allowed": False, "reason": "harassment"}),
        ]
    )
    app.state.ai_service.provider = provider

    allowed = await _chat(client, token, "That umpire needs glasses!")
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["moderation_mode"] == "llm"

    blocked = await _chat(client, token, "You are awful and nobody likes you")
    assert blocked.status_code == 422
    assert "blocked by moderation" in blocked.json()["detail"].lower()
    # Internal prompts and raw provider reasons must not leak to the client.
    assert "strict-but-fair" not in blocked.text
    assert "harassment" not in blocked.text
    assert await _chat_count() == 1
    assert len(provider.calls) == 2
    assert all(call[2] is True for call in provider.calls)  # JSON mode
    assert "MESSAGE_JSON" in provider.calls[0][1]
