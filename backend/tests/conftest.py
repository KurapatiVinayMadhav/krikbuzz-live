"""Shared pytest fixtures.

Tests run against a REAL PostgreSQL test database and a REAL uvicorn server so
HTTP, WebSocket replay, row locking and broadcasts are exercised end-to-end.
Start Postgres with: docker compose up -d db
Then create the test database once:
  docker exec krikbuzz-live-db-1 createdb -U krikbuzz krikbuzz_test
"""
from __future__ import annotations

import asyncio
import os
import socket

# Environment must be set BEFORE importing the application modules.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://krikbuzz:krikbuzz@localhost:5432/krikbuzz_test"
)
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-key-that-is-long-enough-1234567890"
os.environ["ADMIN_EMAIL"] = "admin@test.krikbuzz.dev"
os.environ["ADMIN_PASSWORD"] = "AdminTest#12345"
os.environ["SIMULATOR_ENABLED"] = "false"
os.environ["SIMULATOR_INTERVAL_SECONDS"] = "0.5"
os.environ["LLM_PROVIDER"] = "none"
os.environ["GROQ_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["CORS_ORIGINS"] = "http://localhost:5173"

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
import uvicorn  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import AsyncSessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.seed import seed_all  # noqa: E402

ADMIN_EMAIL = os.environ["ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def server():
    """A real uvicorn server in the test event loop (simulator off, LLM off)."""
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    uv_server = uvicorn.Server(config)
    task = asyncio.create_task(uv_server.serve())
    for _ in range(200):
        if uv_server.started:
            break
        if task.done():
            task.result()  # surface startup errors
        await asyncio.sleep(0.05)
    else:
        uv_server.should_exit = True
        raise RuntimeError("uvicorn test server did not start")

    yield {
        "base_url": f"http://127.0.0.1:{port}",
        "ws_url": f"ws://127.0.0.1:{port}/ws",
        "port": port,
    }

    uv_server.should_exit = True
    try:
        await asyncio.wait_for(task, timeout=15)
    except asyncio.TimeoutError:
        uv_server.force_exit = True
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def reset_database(server):
    """Fresh PostgreSQL schema + seeded demo match/admin before every test."""
    worker = getattr(app.state, "commentary_worker", None)
    if worker is not None:
        for _ in range(200):
            if worker.queue_size == 0:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.12)  # let an in-flight fallback write finish

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        await seed_all(db, get_settings())

    # Deterministic fallback mode unless a test injects a fake provider itself.
    app.state.ai_service.provider = None
    app.state.chat_locks = {}
    yield


@pytest_asyncio.fixture(loop_scope="session")
async def client(server):
    async with httpx.AsyncClient(base_url=server["base_url"], timeout=20.0) as http_client:
        yield http_client


async def signup(client: httpx.AsyncClient, email: str, name: str, password: str = "Password123!") -> dict:
    response = await client.post(
        "/api/auth/signup", json={"email": email, "password": password, "name": name}
    )
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return bearer(response.json()["token"])


async def simulate(client: httpx.AsyncClient, headers: dict[str, str], **payload):
    return await client.post("/api/matches/demo/simulate", headers=headers, json=payload or None)
