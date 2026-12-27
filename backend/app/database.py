"""Async SQLAlchemy engine and session factory."""
from __future__ import annotations

import ssl
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url

from .config import get_settings

settings = get_settings()


def _prepare_engine_kwargs(raw_url: str) -> tuple[str, dict]:
    """Normalise Postgres URLs supplied by hosts (Render, Railway, ...).

    Hosts often hand out ``postgres://`` URLs, sometimes with ``sslmode=require``.
    asyncpg needs the ``postgresql+asyncpg://`` driver and an SSL context rather
    than the libpq-only ``sslmode`` query parameter.
    """
    url = make_url(raw_url)
    connect_args: dict = {}
    if url.drivername.startswith("postgres"):
        url = url.set(drivername="postgresql+asyncpg")
        query = dict(url.query)
        sslmode = query.pop("sslmode", None) or query.pop("ssl", None)
        url = url.set(query=query)
        if sslmode and str(sslmode).lower() not in {"disable", "false", "0"}:
            mode = str(sslmode).lower()
            if mode in {"require", "prefer", "allow"}:
                # Encryption without certificate verification (standard for managed DB "require" mode).
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            else:
                context = ssl.create_default_context()
            connect_args["ssl"] = context
    return url.render_as_string(hide_password=False), connect_args


DATABASE_URL, _CONNECT_ARGS = _prepare_engine_kwargs(settings.database_url)
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine = create_async_engine(
    DATABASE_URL,
    connect_args=_CONNECT_ARGS,
    pool_pre_ping=not IS_SQLITE,
)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding one database session per request."""
    async with AsyncSessionLocal() as session:
        yield session
