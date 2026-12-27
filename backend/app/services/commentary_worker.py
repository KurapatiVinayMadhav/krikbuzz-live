"""Bounded asynchronous commentary pipeline.

The live ball is persisted and broadcast BEFORE a job is placed on this queue,
so slow or failing LLM calls can never delay ball delivery. A single worker
processes jobs in order; each completion is written against the ball's seq and
broadcast as a separate ``commentary`` event. If the LLM fails, or the bounded
queue overflows, deterministic ball-based commentary is stored with source
``fallback`` instead of pretending it came from an LLM.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import update

from ..ai_service import AIService, fallback_commentary
from ..models import Ball

logger = logging.getLogger("krikbuzz.commentary")


class CommentaryWorker:
    def __init__(self, session_factory, hub, ai_service: AIService, *, queue_size: int = 200) -> None:
        self._session_factory = session_factory
        self._hub = hub
        self._ai = ai_service
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
        self._task: asyncio.Task | None = None
        self._overflow_tasks: set[asyncio.Task] = set()
        self._stopping = False

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping = False
            self._task = asyncio.create_task(self._run(), name="commentary-worker")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        # Every ball already in the queue still gets a deterministic record on a graceful shutdown.
        while True:
            try:
                job = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            try:
                await self._persist_and_broadcast(job, fallback_commentary(job), "fallback")
            except Exception as exc:
                logger.warning("Could not store shutdown commentary for seq=%s: %s", job.get("seq"), type(exc).__name__)
            finally:
                self._queue.task_done()
        if self._overflow_tasks:
            await asyncio.gather(*self._overflow_tasks, return_exceptions=True)
            self._overflow_tasks.clear()

    def enqueue(self, ball_event: dict[str, Any]) -> None:
        """Non-blocking enqueue. Called only after the ball has been broadcast."""
        job = {
            "match_id": ball_event["match_id"],
            "seq": ball_event["seq"],
            "batter": ball_event.get("batter"),
            "bowler": ball_event.get("bowler"),
            "runs": ball_event.get("runs"),
            "batter_runs": ball_event.get("batter_runs"),
            "extras": ball_event.get("extras"),
            "extra_type": ball_event.get("extra_type"),
            "is_wicket": ball_event.get("is_wicket"),
            "wicket_type": ball_event.get("wicket_type"),
            "over": ball_event.get("over"),
            "ball": ball_event.get("ball"),
        }
        try:
            self._queue.put_nowait(job)
        except asyncio.QueueFull:
            # Bounded queue overflow: never block the ball feed. Store fallback commentary
            # in a background task so this delivery still gets a labelled record.
            logger.warning("Commentary queue full; recording deterministic fallback for seq=%s", job["seq"])

            async def _overflow(job_copy: dict[str, Any]) -> None:
                try:
                    await self._persist_and_broadcast(job_copy, fallback_commentary(job_copy), "fallback")
                except Exception as exc:
                    logger.error("Overflow commentary failed for seq=%s: %s", job_copy["seq"], type(exc).__name__)

            task = asyncio.create_task(_overflow(job))
            self._overflow_tasks.add(task)
            task.add_done_callback(self._overflow_tasks.discard)

    async def _run(self) -> None:
        while not self._stopping:
            job = await self._queue.get()
            try:
                text, source = await self._ai.generate_commentary(job)
                if source not in {"llm", "fallback"} or not text:
                    text, source = fallback_commentary(job), "fallback"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Commentary generation error for seq=%s: %s", job.get("seq"), type(exc).__name__)
                text, source = fallback_commentary(job), "fallback"
            try:
                await self._persist_and_broadcast(job, text, source)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Commentary persistence failed for seq=%s: %s", job.get("seq"), type(exc).__name__)
            finally:
                self._queue.task_done()

    async def _persist_and_broadcast(self, job: dict[str, Any], text: str, source: str) -> None:
        status = "ok" if source == "llm" else "fallback"
        now = datetime.now(timezone.utc)
        async with self._session_factory() as db:
            result = await db.execute(
                update(Ball)
                .where(Ball.match_id == job["match_id"], Ball.seq == job["seq"])
                .values(
                    commentary=text,
                    commentary_source=source,
                    commentary_status=status,
                    commentary_updated_at=now,
                )
            )
            await db.commit()
        if not result.rowcount:
            logger.error("Commentary target ball not found: match=%s seq=%s", job["match_id"], job["seq"])
            return
        # Separate event: the frontend attaches it to the ball by seq and never lets it change the score.
        self._hub.broadcast(
            job["match_id"],
            {
                "type": "commentary",
                "match_id": job["match_id"],
                "seq": job["seq"],
                "commentary": text,
                "source": source,
                "status": status,
                "commentary_status": status,
            },
        )
