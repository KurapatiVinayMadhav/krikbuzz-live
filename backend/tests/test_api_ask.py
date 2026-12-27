"""Ask the Match: deterministic grounding, refusals, provider validation."""
import pytest

from app.ai_service import LLMProvider
from app.main import app
from app.services.ask_service import FUTURE_REFUSAL, REFUSAL
from conftest import admin_headers

pytestmark = pytest.mark.asyncio(loop_scope="session")

# Verified delivery script (see assertions for the expected totals):
# Over 1: 4, 6, 1, 2, 0, 0  -> 13 runs, Arjun 11 (4,6,1), Vikram 2
# Over 2: 4, wide(1), no-ball + 6 off bat (7), 0, wicket(bowled) -> 12 runs, 1 wicket
# Totals: 25/1 in 1.3 overs, CRR 16.67, Arjun 21(7), sixes 2, fours 2, Harsh Vora 1 wicket.
DELIVERIES = [
    {"runs": 4},
    {"runs": 6},
    {"runs": 1},
    {"runs": 2},
    {"runs": 0},
    {"runs": 0},
    {"runs": 4},
    {"extra_type": "wide"},
    {"runs": 6, "extra_type": "noball"},
    {"runs": 0},
    {"runs": 0, "is_wicket": True, "wicket_type": "bowled"},
]


class FakeAnswerProvider(LLMProvider):
    name = "fake"
    model = "fake-answer-model"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def generate(self, system_prompt, user_prompt, *, json_mode=False, max_tokens=120, temperature=0.4, timeout=12.0):
        self.calls.append({"system": system_prompt, "user": user_prompt})
        return self.responses.pop(0)


async def _ask(client, question):
    return await client.post("/api/matches/demo/ask", json={"question": question})


async def _seed_script(client):
    headers = await admin_headers(client)
    for payload in DELIVERIES:
        response = await client.post("/api/matches/demo/simulate", headers=headers, json=payload)
        assert response.status_code == 200, response.text
    return headers


async def test_ask_validation_and_unknown_match(client):
    assert (await _ask(client, "")).status_code == 422
    assert (await _ask(client, " ")).status_code == 422
    assert (await _ask(client, "x" * 301)).status_code == 422
    missing = await client.post("/api/matches/unknown/ask", json={"question": "What is the current score?"})
    assert missing.status_code == 404


async def test_ask_with_no_deliveries_refuses_to_invent_a_top_scorer(client):
    response = await _ask(client, "Who is the top scorer?")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "fallback"
    assert "no batter" in data["answer"].lower()
    assert data["grounded"] is True


@pytest.mark.parametrize(
    "question,intent,expected_fragments",
    [
        (
            "What is the current score?",
            "current_score",
            ["Bengaluru Blazers", "25/1", "1.3 overs", "16.67", "innings 1"],
        ),
        (
            "Who is the top scorer?",
            "top_scorer",
            ["Arjun Rao", "Bengaluru Blazers", "21 runs", "7 balls"],
        ),
        (
            "Who has taken the most wickets?",
            "top_wickets",
            ["Harsh Vora", "Hyderabad Hawks", "1 wicket", "12 runs", "0.3 overs"],
        ),
        ("How many sixes have been hit?", "sixes", ["2 six", "Arjun Rao", "2"]),
        ("How many fours have been hit?", "fours", ["2 four", "Arjun Rao"]),
        (
            "What is the current run rate?",
            "run_rate",
            ["16.67", "25 runs", "1.3 overs"],
        ),
        (
            "What happened in the last over?",
            "last_over",
            ["Over 2", "in progress", "4 wd nb+6 0 W", "12 runs", "1 wicket"],
        ),
        (
            "Which team is batting?",
            "batting_team",
            ["Bengaluru Blazers", "Hyderabad Hawks", "Rohan Iyer", "Vikram Mehta"],
        ),
        ("What are the extras?", "extras", ["2 extra"]),
        ("Who is the current bowler?", "current_bowler", ["Harsh Vora", "over 2"]),
    ],
)
async def test_ask_grounded_answers_match_verified_database_facts(
    client, question, intent, expected_fragments
):
    await _seed_script(client)
    response = await _ask(client, question)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["intent"] == intent
    assert data["source"] == "fallback"  # no LLM key in tests: never claimed as LLM
    assert data["grounded"] is True
    for fragment in expected_fragments:
        assert fragment in data["answer"], (question, data["answer"], fragment)


async def test_match_scoreboard_matches_the_ask_script(client):
    await _seed_script(client)
    match = (await client.get("/api/matches/demo")).json()
    assert (match["score"], match["wickets"], match["overs"]) == (25, 1, "1.3")
    assert match["run_rate"] == 16.67
    assert match["striker"]["name"] == "Rohan Iyer"
    assert match["non_striker"]["name"] == "Vikram Mehta"
    assert match["bowler"]["name"] == "Harsh Vora"
    assert match["stats"]["sixes"] == 2 and match["stats"]["fours"] == 2
    assert match["stats"]["top_batter"]["name"] == "Arjun Rao"
    assert match["stats"]["top_batter"]["runs"] == 21
    assert match["stats"]["top_bowler"]["name"] == "Harsh Vora"
    assert match["stats"]["top_bowler"]["wickets"] == 1


async def test_unknown_question_returns_polite_refusal(client):
    await _seed_script(client)
    response = await _ask(client, "What is the weather in Bengaluru?")
    assert response.status_code == 200
    data = response.json()
    assert data["answer"] == REFUSAL
    assert data["source"] == "deterministic_refusal"
    assert data["grounded"] is False


async def test_future_question_is_refused_without_calling_the_llm(client):
    await _seed_script(client)
    provider = FakeAnswerProvider([])
    app.state.ai_service.provider = provider
    try:
        response = await _ask(client, "Who will win the match?")
        assert response.status_code == 200
        data = response.json()
        assert data["answer"] == FUTURE_REFUSAL
        assert data["source"] == "deterministic_refusal"
        assert provider.calls == []
    finally:
        app.state.ai_service.provider = None


async def test_llm_rephrasing_is_used_when_it_stays_grounded(client):
    await _seed_script(client)
    provider = FakeAnswerProvider(["Arjun Rao leads the scoring with 21 runs from 7 balls."])
    app.state.ai_service.provider = provider
    try:
        response = await _ask(client, "Who is the top scorer?")
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "llm"
        assert data["answer"] == "Arjun Rao leads the scoring with 21 runs from 7 balls."
        assert len(provider.calls) == 1
        prompt = provider.calls[0]["user"]
        assert "VERIFIED_FACTS" in prompt and '"runs": 21' in prompt
        assert "NEVER" in provider.calls[0]["system"].upper()
    finally:
        app.state.ai_service.provider = None


async def test_llm_invented_number_is_rejected_and_replaced(client):
    await _seed_script(client)
    provider = FakeAnswerProvider(["Arjun Rao is the top scorer with 99 runs from 7 balls."])
    app.state.ai_service.provider = provider
    try:
        response = await _ask(client, "Who is the top scorer?")
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "fallback"
        assert "99" not in data["answer"]
        assert (
            "Arjun Rao (Bengaluru Blazers) is the top scorer in this match with 21 runs from 7 balls."
            == data["answer"]
        )
        assert len(provider.calls) == 1
    finally:
        app.state.ai_service.provider = None


async def test_llm_failure_falls_back_to_verified_answer(client):
    await _seed_script(client)
    provider = FakeAnswerProvider([])  # raises when asked to generate
    app.state.ai_service.provider = provider
    try:
        response = await _ask(client, "What is the current run rate?")
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "fallback"
        assert "16.67" in data["answer"]
    finally:
        app.state.ai_service.provider = None
