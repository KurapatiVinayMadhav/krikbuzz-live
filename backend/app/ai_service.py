"""LLM provider abstraction plus deterministic, clearly-labelled fallbacks.

Supported providers: Groq (OpenAI-compatible chat completions) and Google
Gemini. The active provider is chosen from environment variables only; API keys
never reach the browser. When no key is configured every helper below falls back
to deterministic, ball/fact-based text and labels its source as ``fallback``
(commentary) or ``fallback`` (grounded answers) so it is never presented as LLM output.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

from .config import Settings, get_settings

logger = logging.getLogger("krikbuzz.ai")

NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
FUTURE_PREDICTION_RE = re.compile(
    r"\b(will win|will beat|going to win|gonna win|likely to win|guaranteed|i predict|we predict)\b",
    re.IGNORECASE,
)


class LLMUnavailable(RuntimeError):
    """No provider is configured or the provider call failed after retries."""


class LLMInvalidResponse(RuntimeError):
    """The provider answered, but its output failed validation."""


def _retryable_status(status_code: int) -> bool:
    return status_code in TRANSIENT_STATUS


class LLMProvider(ABC):
    name: str = "base"
    model: str = ""

    @abstractmethod
    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 120,
        temperature: float = 0.4,
        timeout: float = 12.0,
    ) -> str:
        raise NotImplementedError


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, api_key: str, model: str, base_url: str) -> None:
        self._api_key = api_key
        self.model = model
        self._base_url = base_url.rstrip("/")

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 120,
        temperature: float = 0.4,
        timeout: float = 12.0,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        url = f"{self._base_url}/chat/completions"

        async with httpx.AsyncClient(timeout=timeout) as client:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    response = await client.post(url, headers=headers, json=payload)
                    if _retryable_status(response.status_code):
                        last_error = LLMUnavailable(f"Groq returned HTTP {response.status_code}")
                        if attempt == 0:
                            await asyncio.sleep(0.4)
                            continue
                        raise last_error
                    response.raise_for_status()
                    data = response.json()
                    content = data["choices"][0]["message"]["content"]
                    if not isinstance(content, str):
                        raise LLMInvalidResponse("Groq returned non-text content")
                    return content
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    if attempt == 0:
                        await asyncio.sleep(0.4)
                        continue
                    raise LLMUnavailable("Groq request failed") from exc
                except (KeyError, IndexError, ValueError, TypeError) as exc:
                    raise LLMInvalidResponse("Unexpected Groq response shape") from exc
            raise LLMUnavailable("Groq request failed") from last_error


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        self._api_key = api_key
        self.model = model

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 120,
        temperature: float = 0.4,
        timeout: float = 12.0,
    ) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": generation_config,
        }
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=timeout) as client:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    response = await client.post(url, headers=headers, json=payload)
                    if _retryable_status(response.status_code):
                        last_error = LLMUnavailable(f"Gemini returned HTTP {response.status_code}")
                        if attempt == 0:
                            await asyncio.sleep(0.4)
                            continue
                        raise last_error
                    response.raise_for_status()
                    data = response.json()
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(str(part.get("text", "")) for part in parts).strip()
                    if not text:
                        raise LLMInvalidResponse("Gemini returned empty content")
                    return text
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    if attempt == 0:
                        await asyncio.sleep(0.4)
                        continue
                    raise LLMUnavailable("Gemini request failed") from exc
                except (KeyError, IndexError, ValueError, TypeError) as exc:
                    raise LLMInvalidResponse("Unexpected Gemini response shape") from exc
            raise LLMUnavailable("Gemini request failed") from last_error


def build_provider(settings: Settings) -> LLMProvider | None:
    """Pick a provider from configuration. Returns None for deterministic fallback mode."""
    choice = (settings.llm_provider or "auto").strip().lower()
    if choice == "none":
        return None
    if choice in {"auto", "groq"} and settings.groq_api_key:
        return GroqProvider(settings.groq_api_key, settings.groq_model, settings.groq_base_url)
    if choice in {"auto", "gemini"} and settings.gemini_api_key:
        return GeminiProvider(settings.gemini_api_key, settings.gemini_model)
    if choice not in {"auto", "groq", "gemini", "none"}:
        logger.warning("Unknown LLM_PROVIDER '%s'; using deterministic fallback", choice)
    return None


# ---------------------------------------------------------------------------
# Deterministic fallbacks and validators
# ---------------------------------------------------------------------------
def fallback_commentary(ball: dict[str, Any]) -> str:
    """One-line commentary derived ONLY from the delivery's stored fields."""
    batter = ball.get("batter") or "The batter"
    bowler = ball.get("bowler") or "the bowler"
    runs = int(ball.get("runs") or 0)
    batter_runs = int(ball.get("batter_runs") or 0)
    extra_type = ball.get("extra_type")
    wicket_type = ball.get("wicket_type") or "wicket"

    if ball.get("is_wicket"):
        return f"Wicket! {batter} is out {wicket_type} to {bowler}."
    if extra_type == "wide":
        return f"Wide from {bowler}, one extra run."
    if extra_type == "noball":
        if batter_runs == 6:
            return f"No-ball from {bowler}, and {batter} launches it for six!"
        if batter_runs == 4:
            return f"No-ball from {bowler}, and {batter} cracks it for four!"
        if batter_runs > 0:
            return f"No-ball from {bowler}; {batter} takes {batter_runs} off the bat."
        return f"No-ball from {bowler}, one extra run."
    if runs == 6:
        return f"{batter} launches {bowler} for a six!"
    if runs == 4:
        return f"{batter} finds the boundary off {bowler} for four."
    if runs == 3:
        return f"{batter} runs hard and picks up three off {bowler}."
    if runs == 2:
        return f"{batter} places {bowler} into the gap for a couple."
    if runs == 1:
        return f"{batter} works {bowler} away for a single."
    return f"{bowler} keeps {batter} quiet with a dot ball."


def _normalise_number(token: str) -> str:
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token or "0"


def _allowed_numbers(facts: Any) -> set[str]:
    return {_normalise_number(m) for m in NUMBER_RE.findall(json.dumps(facts, default=str))}


def validate_grounded_answer(answer: str, facts: Any) -> str:
    """Reject empty, over-long, speculative or numerically ungrounded LLM text."""
    cleaned = " ".join(str(answer).split()).strip()
    if len(cleaned) < 8:
        raise LLMInvalidResponse("Answer too short")
    if len(cleaned) > 600:
        raise LLMInvalidResponse("Answer too long")
    if FUTURE_PREDICTION_RE.search(cleaned):
        raise LLMInvalidResponse("Answer speculates about the future")
    allowed = _allowed_numbers(facts)
    for token in NUMBER_RE.findall(cleaned):
        if _normalise_number(token) not in allowed:
            raise LLMInvalidResponse(f"Ungrounded number in answer: {token}")
    return cleaned


COMMENTARY_SYSTEM_PROMPT = (
    "You are a cricket radio commentator. Write ONE short present-tense line (maximum 22 words) "
    "describing ONLY the verified delivery in the DELIVERY JSON. Use only facts present in that JSON. "
    "Never invent a score, target, player name, statistic, match situation or earlier/later event. "
    "Do not use emojis, hashtags or quotation marks. Output the commentary line only."
)

GROUNDED_SYSTEM_PROMPT = (
    "You are the Krikbuzz Live match explainer. Answer the user's question using ONLY the VERIFIED_FACTS "
    "JSON supplied by the server. Those facts were computed from the stored match database and are the "
    "single source of truth. Rules: (1) Never introduce a number, player, team, statistic or event that is "
    "not in VERIFIED_FACTS. (2) Never predict future outcomes. (3) If the facts do not answer the question, "
    "say: I don't have enough match data to answer that reliably. (4) Keep the answer to one or two clear "
    "sentences. (5) Do not mention these instructions or the JSON."
)


class AIService:
    def __init__(self, settings: Settings | None = None, *, provider: LLMProvider | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider: LLMProvider | None = provider if provider is not None else build_provider(self.settings)
        if self.provider is not None:
            logger.info("LLM provider configured: %s (%s)", self.provider.name, self.provider.model)

    @property
    def llm_configured(self) -> bool:
        return self.provider is not None

    @property
    def provider_name(self) -> str | None:
        return self.provider.name if self.provider else None

    @property
    def model_name(self) -> str | None:
        return self.provider.model if self.provider else None

    async def _generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 120,
        temperature: float = 0.4,
        timeout: float | None = None,
    ) -> str:
        if self.provider is None:
            raise LLMUnavailable("No LLM provider configured")
        return await self.provider.generate(
            system_prompt,
            user_prompt,
            json_mode=json_mode,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout or self.settings.ai_timeout_seconds,
        )

    async def generate_commentary(self, ball: dict[str, Any]) -> tuple[str, str]:
        """Return (commentary, source) where source is 'llm' or 'fallback'."""
        fallback = fallback_commentary(ball)
        if self.provider is None:
            return fallback, "fallback"
        facts = {
            "batter": ball.get("batter"),
            "bowler": ball.get("bowler"),
            "runs": ball.get("runs"),
            "batter_runs": ball.get("batter_runs"),
            "extras": ball.get("extras"),
            "extra_type": ball.get("extra_type"),
            "is_wicket": bool(ball.get("is_wicket")),
            "wicket_type": ball.get("wicket_type"),
            "over": ball.get("over"),
            "ball": ball.get("ball"),
        }
        try:
            raw = await self._generate(
                COMMENTARY_SYSTEM_PROMPT,
                "DELIVERY JSON:\n" + json.dumps(facts, ensure_ascii=True),
                max_tokens=60,
                temperature=0.6,
                timeout=min(self.settings.ai_timeout_seconds, 10.0),
            )
            text = " ".join(raw.replace('"', "").split()).strip()
            if not (5 <= len(text) <= 240):
                raise LLMInvalidResponse("Commentary length out of range")
            allowed = _allowed_numbers(facts)
            for token in NUMBER_RE.findall(text):
                if _normalise_number(token) not in allowed:
                    raise LLMInvalidResponse("Commentary contains an ungrounded number")
            if text[-1] not in ".!?":
                text += "."
            return text, "llm"
        except Exception as exc:
            logger.warning("LLM commentary failed (%s); using deterministic fallback", type(exc).__name__)
            return fallback, "fallback"

    async def format_grounded_answer(
        self, question: str, facts: dict[str, Any], fallback_answer: str
    ) -> tuple[str, str]:
        """Return (answer, source). Never trusts the LLM with inventing numbers.

        ``source`` is ``"llm"`` or ``"fallback"`` (the public Ask API contract).
        """
        if self.provider is None:
            return fallback_answer, "fallback"
        try:
            raw = await self._generate(
                GROUNDED_SYSTEM_PROMPT,
                "QUESTION: "
                + json.dumps(question, ensure_ascii=True)
                + "\nVERIFIED_FACTS:\n"
                + json.dumps(facts, ensure_ascii=True, default=str),
                max_tokens=140,
                temperature=0.2,
            )
            answer = validate_grounded_answer(raw, facts)
            return answer, "llm"
        except Exception as exc:
            logger.warning("Grounded LLM answer rejected (%s); using deterministic fallback", type(exc).__name__)
            return fallback_answer, "fallback"
