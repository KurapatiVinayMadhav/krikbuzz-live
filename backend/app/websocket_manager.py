"""In-process WebSocket hub with race-free replay -> live synchronisation.

Reconnect algorithm (see ARCHITECTURE.md for the full walkthrough):

1. ``handle_connection`` registers the new ClientConnection in the match room
   BEFORE reading anything from the database. From this moment every live
   broadcast is appended to that client's private bounded queue.
2. It captures a high-water mark: ``MAX(seq)`` for the match.
3. It reads persisted balls with ``since < seq <= high_water`` in ascending
   order and sends them directly on the socket.
4. It synchronously drains the private queue: ball events already covered by
   history (seq <= last_sent_seq) are dropped, the remaining ball events are
   sorted by seq, and non-ball events are forwarded afterwards.
5. The connection switches to live mode and a sender task drains the queue.
   ``last_sent_seq`` is checked again for every ball, so even a ball that was
   committed before the high-water read but broadcast after it can never be
   delivered twice.

Broadcasting is synchronous (put_nowait) so one slow client can never block the
simulator or other fans. A client whose queue overflows or whose socket send
times out is disconnected; it can reconnect with its last seq and recover.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from .models import Ball
from .services.stats_service import build_match_summary, serialize_ball

logger = logging.getLogger("krikbuzz.websocket")


@dataclass(eq=False)
class ClientConnection:
    websocket: WebSocket
    match_id: str
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    last_sent_seq: int = 0
    replaying: bool = True
    closed: bool = False


class WebSocketManager:
    def __init__(
        self,
        session_factory,
        *,
        client_queue_size: int = 500,
        send_timeout_seconds: float = 10.0,
    ) -> None:
        self._session_factory = session_factory
        self._client_queue_size = client_queue_size
        self._send_timeout = send_timeout_seconds
        self._rooms: dict[str, set[ClientConnection]] = {}

    # ------------------------------------------------------------------
    # Room bookkeeping and fan-out
    # ------------------------------------------------------------------
    def connection_count(self, match_id: str | None = None) -> int:
        if match_id is not None:
            return len(self._rooms.get(match_id, ()))
        return sum(len(room) for room in self._rooms.values())

    def register(self, conn: ClientConnection) -> None:
        self._rooms.setdefault(conn.match_id, set()).add(conn)

    def unregister(self, conn: ClientConnection) -> None:
        conn.closed = True
        room = self._rooms.get(conn.match_id)
        if room is not None:
            room.discard(conn)
            if not room:
                self._rooms.pop(conn.match_id, None)

    def broadcast(self, match_id: str, event: dict) -> None:
        """Queue an event for every connected client of a match. Never awaits."""
        for conn in list(self._rooms.get(match_id, ())):
            if conn.closed:
                continue
            try:
                conn.queue.put_nowait(event)
            except asyncio.QueueFull:
                # Slow or broken client: drop it instead of blocking everyone else.
                logger.warning("Dropping slow WebSocket client for match=%s (queue full)", match_id)
                self.unregister(conn)
                asyncio.create_task(self._safe_close(conn.websocket))

    async def _safe_close(self, websocket: WebSocket, code: int = 1013) -> None:
        try:
            await websocket.close(code=code)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------
    async def handle_connection(self, websocket: WebSocket, match_id: str, since: int) -> None:
        await websocket.accept()

        async with self._session_factory() as db:
            summary = await build_match_summary(db, match_id)
        if summary is None:
            await websocket.send_json({"type": "error", "detail": "Match not found"})
            await self._safe_close(websocket, code=4404)
            return

        conn = ClientConnection(
            websocket=websocket,
            match_id=match_id,
            queue=asyncio.Queue(maxsize=self._client_queue_size),
            last_sent_seq=since,
        )

        # Step 1: register first so live broadcasts are captured during replay.
        self.register(conn)
        sender_task: asyncio.Task | None = None
        receiver_task: asyncio.Task | None = None
        try:
            # Step 2: capture high-water mark and current authoritative state.
            async with self._session_factory() as db:
                high_water = int(
                    await db.scalar(
                        select(func.coalesce(func.max(Ball.seq), 0)).where(Ball.match_id == match_id)
                    )
                    or 0
                )
                sync_summary = await build_match_summary(db, match_id)

            await websocket.send_json(
                {
                    "type": "sync",
                    "match_id": match_id,
                    "since": since,
                    "high_water": high_water,
                    "server_last_seq": sync_summary["last_seq"] if sync_summary else high_water,
                    "state": sync_summary,
                }
            )

            # Step 3: fetch and send persisted history through the high-water mark.
            async with self._session_factory() as db:
                history = list(
                    (
                        await db.scalars(
                            select(Ball)
                            .where(Ball.match_id == match_id, Ball.seq > since, Ball.seq <= high_water)
                            .order_by(Ball.seq.asc())
                        )
                    ).all()
                )
            for ball in history:
                event = serialize_ball(ball)
                await websocket.send_json(event)
                conn.last_sent_seq = ball.seq

            # Step 4: synchronously drain events buffered during replay.
            buffered: list[dict] = []
            while True:
                try:
                    buffered.append(conn.queue.get_nowait())
                except asyncio.QueueEmpty:
                    break

            pending_balls: dict[int, dict] = {}
            other_events: list[dict] = []
            for event in buffered:
                if event.get("type") == "ball":
                    seq = event.get("seq")
                    if isinstance(seq, int) and seq > conn.last_sent_seq:
                        pending_balls[seq] = event
                else:
                    other_events.append(event)

            for seq in sorted(pending_balls):
                await websocket.send_json(pending_balls[seq])
                conn.last_sent_seq = seq
            for event in other_events:
                await websocket.send_json(event)

            # Step 5: normal live mode.
            conn.replaying = False
            sender_task = asyncio.create_task(self._sender_loop(conn))
            receiver_task = asyncio.create_task(self._receiver_loop(conn))
            done, pending = await asyncio.wait(
                {sender_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception() if not task.cancelled() else None
                if exc and not isinstance(exc, WebSocketDisconnect):
                    logger.debug("WebSocket task ended: %s", type(exc).__name__)
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # broken pipe, send timeout, invalid state after disconnect
            logger.debug("WebSocket connection closed: %s", type(exc).__name__)
        finally:
            self.unregister(conn)
            for task in (sender_task, receiver_task):
                if task is not None and not task.done():
                    task.cancel()
            if sender_task is not None or receiver_task is not None:
                await asyncio.gather(
                    *[t for t in (sender_task, receiver_task) if t is not None], return_exceptions=True
                )

    async def _sender_loop(self, conn: ClientConnection) -> None:
        while not conn.closed:
            event = await conn.queue.get()
            if conn.closed:
                return
            if event.get("type") == "ball":
                seq = event.get("seq")
                if not isinstance(seq, int):
                    continue
                if seq <= conn.last_sent_seq:
                    # Already delivered by replay (or a duplicate broadcast).
                    continue
                conn.last_sent_seq = seq
            try:
                await asyncio.wait_for(conn.websocket.send_json(event), timeout=self._send_timeout)
            except Exception:
                self.unregister(conn)
                return

    async def _receiver_loop(self, conn: ClientConnection) -> None:
        try:
            while not conn.closed:
                message = await conn.websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                if message.get("text") == "ping":
                    try:
                        conn.queue.put_nowait({"type": "pong"})
                    except asyncio.QueueFull:
                        pass
        except WebSocketDisconnect:
            return
        except Exception:
            return
        finally:
            self.unregister(conn)
