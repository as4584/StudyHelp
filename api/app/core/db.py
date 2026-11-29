"""Async SQLAlchemy engine/session. Schema is owned by Alembic, never create_all()."""

from collections.abc import AsyncIterator

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        # A slow or paused database fails fast instead of holding a function open.
        args = {"timeout": 5, "command_timeout": 15}
        if settings.database_pool == "none":
            _engine = create_async_engine(
                settings.database_url, poolclass=NullPool, connect_args=args
            )
        else:
            _engine = create_async_engine(
                settings.database_url, pool_pre_ping=True, connect_args=args
            )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def reset_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


async def get_session(background: BackgroundTasks) -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        # Work that must wait until the response is sent (emails after the commit).
        session.info["background"] = background
        yield session
