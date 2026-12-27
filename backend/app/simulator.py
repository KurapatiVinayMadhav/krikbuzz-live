"""Always-live demo match simulator.

A single asyncio task is started from FastAPI's lifespan. It generates one
realistic delivery every SIMULATOR_INTERVAL_SECONDS (default 2.5s), hands it to
the same authoritative MatchService used by the admin simulate endpoint, and
repeats forever. It never touches the database or WebSockets directly.
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Awaitable, Callable

from .cricket_engine import DeliveryInput

logger = logging.getLogger("krikbuzz.simulator")

WIDE_PROBABILITY = 0.03
NO_BALL_PROBABILITY = 0.02
WICKET_PROBABILITY = 0.055

WICKET_TYPES = ("bowled", "caught", "lbw", "stumped")
WICKET_WEIGHTS = (0.40, 0.36, 0.14, 0.10)

LEGAL_RUNS = (0, 1, 2, 3, 4, 6)
LEGAL_WEIGHTS = (0.30, 0.34, 0.13, 0.03, 0.13, 0.07)

NO_BALL_RUNS = (0, 1, 4, 6)
NO_BALL_WEIGHTS = (0.36, 0.28, 0.21, 0.15)


def generate_delivery(rng: random.Random | None = None) -> DeliveryInput:
    """Generate a realistic delivery. Wickets, wides and no-balls are occasional."""
    rng = rng or random.Random()
    roll = rng.random()
    if roll < WIDE_PROBABILITY:
        return DeliveryInput(runs_off_bat=0, extra_type="wide")
    if roll < WIDE_PROBABILITY + NO_BALL_PROBABILITY:
        runs = rng.choices(NO_BALL_RUNS, weights=NO_BALL_WEIGHTS, k=1)[0]
        return DeliveryInput(runs_off_bat=runs, extra_type="noball")
    if roll < WIDE_PROBABILITY + NO_BALL_PROBABILITY + WICKET_PROBABILITY:
        wicket_type = rng.choices(WICKET_TYPES, weights=WICKET_WEIGHTS, k=1)[0]
        return DeliveryInput(runs_off_bat=0, is_wicket=True, wicket_type=wicket_type)
    runs = rng.choices(LEGAL_RUNS, weights=LEGAL_WEIGHTS, k=1)[0]
    return DeliveryInput(runs_off_bat=runs)


DeliverCallback = Callable[[str, DeliveryInput], Awaitable[dict]]


class DemoSimulator:
    """Owns exactly one background loop and stops cleanly on application shutdown."""

    def __init__(self, deliver: DeliverCallback, match_id: str, interval_seconds: float, seed: int | None = None) -> None:
        self._deliver = deliver
        self.match_id = match_id
        self.interval_seconds = interval_seconds
        self._rng = random.Random(seed)
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            return  # Never start a second uncontrolled simulator.
        self._task = asyncio.create_task(self._loop(), name="demo-simulator")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None

    async def _loop(self) -> None:
        logger.info("Demo simulator started (match=%s, interval=%ss)", self.match_id, self.interval_seconds)
        try:
            while True:
                try:
                    delivery = generate_delivery(self._rng)
                    await self._deliver(self.match_id, delivery)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Keep the always-live loop alive after transient DB/network errors.
                    logger.error("Simulator delivery failed: %s: %s", type(exc).__name__, exc)
                await asyncio.sleep(self.interval_seconds)
        except asyncio.CancelledError:
            logger.info("Demo simulator stopped")
            raise
