"""Unit tests for AI provider abstraction, grounded validation, moderation and fallbacks."""
import asyncio
import json

import pytest

from app.ai_service import (
    AIService,
    GeminiProvider,
    GroqProvider,
    LLMProvider,
    LLMUnavailable,
    build_provider,
    fallback_commentary,
    validate_grounded_answer,
)
from app.config import Settings
from app.moderation_service import fallback_moderation, moderate_text
from app.services.ask_service import FUTURE_REFUSAL, REFUSAL, detect_intent


class FakeProvider(LLMProvider):
    name = "fake"
    model = "fake-model-v1"

    def __init__(self, responses=None, *, error: Exception | None = None, delay: float = 0.0):
        self.responses = list(responses or [])
        self.error = error
        self.delay = delay
        self.calls: list[dict] = []

    async def generate(self, system_prompt, user_prompt, *, json_mode=False, max_tokens=120, temperature=0.4, timeout=12.0):
        self.calls.append(
            {
                "system": system_prompt,
                "user": user_prompt,
                "json_mode": json_mode,
                "max_tokens": max_tokens,
            }
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        if not self.responses:
            raise LLMUnavailable("No fake response queued")
        return self.responses.pop(0)


def ball(**overrides):
    base = {
        "batter": "Arjun Rao",
        "bowler": "Kabir Sen",
        "runs": 4,
        "batter_runs": 4,
        "extras": 0,
        "extra_type": None,
        "is_wicket": False,
        "wicket_type": None,
        "over": 3,
        "ball": 2,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------
def test_provider_selection_auto_prefers_groq_then_gemini_then_none():
    groq_settings = Settings(_env_file=None, llm_provider="auto", groq_api_key="g-key", gemini_api_key="gem-key")
    assert isinstance(build_provider(groq_settings), GroqProvider)

    gemini_settings = Settings(_env_file=None, llm_provider="auto", groq_api_key="", gemini_api_key="gem-key")
    assert isinstance(build_provider(gemini_settings), GeminiProvider)

    none_settings = Settings(_env_file=None, llm_provider="auto", groq_api_key="", gemini_api_key="")
    assert build_provider(none_settings) is None


def test_provider_selection_explicit_and_disabled():
    forced_none = Settings(_env_file=None, llm_provider="none", groq_api_key="g-key", gemini_api_key="gem-key")
    assert build_provider(forced_none) is None
    forced_gemini = Settings(_env_file=None, llm_provider="gemini", groq_api_key="g-key", gemini_api_key="gem-key")
    assert isinstance(build_provider(forced_gemini), GeminiProvider)
    missing_key = Settings(_env_file=None, llm_provider="groq", groq_api_key="", gemini_api_key="gem-key")
    assert build_provider(missing_key) is None


def test_ai_service_without_provider_is_explicitly_in_fallback_mode():
    service = AIService(Settings(_env_file=None, llm_provider="none", groq_api_key="", gemini_api_key=""))
    assert service.llm_configured is False
    assert service.provider_name is None
    assert service.model_name is None


# ---------------------------------------------------------------------------
# Commentary fallback and LLM validation
# ---------------------------------------------------------------------------
def test_fallback_commentary_covers_all_event_types_without_inventing_scores():
    six = fallback_commentary(ball(runs=6, batter_runs=6))
    assert "Arjun Rao" in six and "six" in six.lower()
    assert "Kabir Sen" in six

    four = fallback_commentary(ball())
    assert "boundary" in four.lower() and "four" in four.lower()

    dot = fallback_commentary(ball(runs=0, batter_runs=0))
    assert "dot" in dot.lower()

    single = fallback_commentary(ball(runs=1, batter_runs=1))
    assert "single" in single.lower()

    wide = fallback_commentary(ball(runs=1, batter_runs=0, extras=1, extra_type="wide"))
    assert "wide" in wide.lower()

    noball = fallback_commentary(ball(runs=7, batter_runs=6, extras=1, extra_type="noball"))
    assert "no-ball" in noball.lower() and "six" in noball.lower()

    wicket = fallback_commentary(ball(runs=0, batter_runs=0, is_wicket=True, wicket_type="bowled"))
    assert wicket.startswith("Wicket!") and "Arjun Rao" in wicket and "bowled" in wicket


async def test_commentary_uses_llm_only_when_output_passes_validation():
    good = FakeProvider(["Arjun Rao drives Kabir Sen through the covers for four!"])
    service = AIService(provider=good)
    text, source = await service.generate_commentary(ball())
    assert source == "llm"
    assert text.startswith("Arjun Rao drives")
    assert len(good.calls) == 1
    assert "DELIVERY JSON" in good.calls[0]["user"]
    assert "Never invent" in good.calls[0]["system"]


async def test_commentary_with_invented_number_falls_back_and_is_labelled():
    bad = FakeProvider(["Arjun Rao now has 57 runs after that boundary!"])
    service = AIService(provider=bad)
    text, source = await service.generate_commentary(ball())
    assert source == "fallback"
    assert "57" not in text
    assert text == fallback_commentary(ball())


async def test_commentary_with_failing_provider_falls_back():
    service = AIService(provider=FakeProvider(error=RuntimeError("provider down")))
    text, source = await service.generate_commentary(ball(runs=6, batter_runs=6))
    assert source == "fallback"
    assert text == fallback_commentary(ball(runs=6, batter_runs=6))


async def test_commentary_with_no_provider_never_pretends_to_be_llm():
    service = AIService(Settings(_env_file=None, llm_provider="none", groq_api_key="", gemini_api_key=""))
    text, source = await service.generate_commentary(ball())
    assert source == "fallback"
    assert text == fallback_commentary(ball())


# ---------------------------------------------------------------------------
# Grounded answer validation
# ---------------------------------------------------------------------------
FACTS = {
    "scope": "current match",
    "top_scorer": {"name": "Arjun Rao", "team": "Bengaluru Blazers", "runs": 21, "balls": 7, "strike_rate": 300.0},
}
FALLBACK = "Arjun Rao (Bengaluru Blazers) is the top scorer in this match with 21 runs from 7 balls."


def test_validate_grounded_answer_accepts_numbers_present_in_facts():
    answer = "Arjun Rao leads the scoring with 21 runs from 7 balls."
    assert validate_grounded_answer(answer, FACTS) == answer
    # 300.0 and 300.00 normalise to the same numeric token.
    assert "300.00" in validate_grounded_answer("Arjun Rao has a strike rate of 300.00.", FACTS)


def test_validate_grounded_answer_rejects_ungrounded_number():
    with pytest.raises(Exception):
        validate_grounded_answer("Arjun Rao has 99 runs.", FACTS)


def test_validate_grounded_answer_rejects_future_speculation_and_empty_text():
    with pytest.raises(Exception):
        validate_grounded_answer("Arjun Rao will win the match with 21 runs.", FACTS)
    with pytest.raises(Exception):
        validate_grounded_answer("", FACTS)


async def test_grounded_answer_llm_valid_path():
    provider = FakeProvider(["Arjun Rao leads the scoring with 21 runs from 7 balls."])
    service = AIService(provider=provider)
    answer, source = await service.format_grounded_answer("Who is the top scorer?", FACTS, FALLBACK)
    assert source == "llm"
    assert answer == "Arjun Rao leads the scoring with 21 runs from 7 balls."
    assert "VERIFIED_FACTS" in provider.calls[0]["user"]
    assert "Never introduce a number" in provider.calls[0]["system"]


async def test_grounded_answer_invented_number_is_replaced_by_deterministic_fallback():
    service = AIService(provider=FakeProvider(["Arjun Rao is the top scorer with 99 runs from 7 balls."]))
    answer, source = await service.format_grounded_answer("Who is the top scorer?", FACTS, FALLBACK)
    assert source == "fallback"
    assert answer == FALLBACK
    assert "99" not in answer


async def test_grounded_answer_future_claim_is_replaced_by_fallback():
    service = AIService(provider=FakeProvider(["Arjun Rao will win the match with 21 runs."]))
    answer, source = await service.format_grounded_answer("Who will win?", FACTS, FALLBACK)
    assert source == "fallback"
    assert answer == FALLBACK


async def test_grounded_answer_provider_failure_uses_deterministic_fallback():
    service = AIService(provider=FakeProvider(error=RuntimeError("down")))
    answer, source = await service.format_grounded_answer("Who is the top scorer?", FACTS, FALLBACK)
    assert source == "fallback"
    assert answer == FALLBACK


async def test_grounded_answer_without_provider_is_labelled_deterministic():
    service = AIService(Settings(_env_file=None, llm_provider="none", groq_api_key="", gemini_api_key=""))
    answer, source = await service.format_grounded_answer("Who is the top scorer?", FACTS, FALLBACK)
    assert source == "fallback"
    assert answer == FALLBACK


# ---------------------------------------------------------------------------
# Intent detection
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "question,intent",
    [
        ("What is the current score?", "current_score"),
        ("Who is the top scorer?", "top_scorer"),
        ("Who has taken the most wickets?", "top_wickets"),
        ("How many sixes have been hit?", "sixes"),
        ("What is the current run rate?", "run_rate"),
        ("What happened in the last over?", "last_over"),
        ("Which team is batting?", "batting_team"),
        ("How many fours have been hit?", "fours"),
        ("What is the target?", "chase"),
        ("Who is the current bowler?", "current_bowler"),
        ("How many extras have been conceded?", "extras"),
    ],
)
def test_detect_supported_intents(question, intent):
    assert detect_intent(question) == intent


@pytest.mark.parametrize(
    "question",
    ["Who will win the match?", "What will be the final score?", "Will Bengaluru win today?", "Predict the result"],
)
def test_detect_future_questions(question):
    assert detect_intent(question) == "future"


@pytest.mark.parametrize(
    "question",
    ["What is the weather in Bengaluru?", "Who is the best fielder in the world?", "Tell me a joke", "What did the toss winner choose?"],
)
def test_detect_unknown_questions(question):
    assert detect_intent(question) == "unknown"


def test_refusal_constants_are_polite():
    assert "don't have enough match data" in REFUSAL
    assert "future" in FUTURE_REFUSAL.lower()


# ---------------------------------------------------------------------------
# Moderation: deterministic fallback
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "You are a fucking idiot",
        "f u c k off",  # spaced letters are not matched by the simple fallback (documented limitation)
    ],
)
def test_fallback_flags_or_limits_abuse(text):
    result = fallback_moderation(text)
    if "f u c k" in text:
        # The fallback does not catch letter-spaced evasion; the LLM classifier is expected to.
        assert result.allowed is True
    else:
        assert result.allowed is False
        assert result.mode == "fallback"


@pytest.mark.parametrize(
    "text",
    [
        "I will kill you after the match",
        "kill yourself",
        "you are a loser and an idiot",
        "shut your mouth",
        "you are a worthless clown",
        "fucking pathetic shot",
        "stfu you bitch",
    ],
)
def test_fallback_blocks_threats_harassment_and_profanity(text):
    result = fallback_moderation(text)
    assert result.allowed is False, text
    assert result.reason in {"threat", "self_harm", "harassment", "profanity", "hate_speech"}


@pytest.mark.parametrize(
    "text",
    [
        "Great shot!",
        "What a poor shot by Arjun Rao, terrible selection.",
        "The umpire had a shocker there!",
        "We need a boundary here, come on Blazers!",
        "That was a brilliant catch, Hawks are favourites now.",
        "Arjun Rao is batting beautifully today.",
        "Pressure is building, dot balls are gold.",
        "What a six!",
    ],
)
def test_fallback_allows_normal_cricket_banter(text):
    result = fallback_moderation(text)
    assert result.allowed is True, text
    assert result.mode == "fallback"


def test_fallback_leetspeak_is_normalised():
    assert fallback_moderation("sh1t shot").allowed is False
    assert fallback_moderation("you are a b1tch").allowed is False


async def test_moderation_uses_llm_json_when_available():
    provider = FakeProvider(['```json\n{"allowed": false, "reason": "harassment"}\n```'])
    service = AIService(provider=provider)
    result = await moderate_text("you are terrible at everything", service)
    assert result.allowed is False
    assert result.mode == "llm"
    assert result.reason == "harassment"
    assert provider.calls[0]["json_mode"] is True
    assert "MESSAGE_JSON" in provider.calls[0]["user"]


async def test_moderation_llm_allow():
    provider = FakeProvider([json.dumps({"allowed": True, "reason": "cricket banter"})])
    result = await moderate_text("What a shocking decision by the umpire!", AIService(provider=provider))
    assert result.allowed is True and result.mode == "llm"


@pytest.mark.parametrize(
    "bad_output",
    [
        '{"allowed": "false", "reason": "wrong type"}',
        "not json at all",
        '{"reason": "missing allowed"}',
    ],
)
async def test_moderation_malformed_llm_output_falls_back(bad_output):
    provider = FakeProvider([bad_output])
    result = await moderate_text("I will kill you", AIService(provider=provider))
    assert result.mode == "fallback"
    assert result.allowed is False  # deterministic safety net caught the threat


async def test_moderation_llm_failure_falls_back_to_rules():
    provider = FakeProvider(error=RuntimeError("timeout"))
    result = await moderate_text("Great shot!", AIService(provider=provider))
    assert result.mode == "fallback"
    assert result.allowed is True

    provider2 = FakeProvider(error=RuntimeError("timeout"))
    result2 = await moderate_text("I will kill you", AIService(provider=provider2))
    assert result2.mode == "fallback"
    assert result2.allowed is False
