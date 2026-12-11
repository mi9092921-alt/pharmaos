"""Async database engine & session (SQLAlchemy 2.0).

Models MIRROR the SQL schema in supabase/migrations/ — the migrations are the
single source of schema truth (no Alembic; CLAUDE.md database policy).
"""

import logging
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from pharmaos_api.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None

logger = logging.getLogger(__name__)


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        # The session timezone carries EVERY local-day semantic (Z-report,
        # daily invoice sequences, report date windows, CURRENT_DATE). Without
        # it a docker PG defaults to UTC and a 00:30-local sale lands on the
        # wrong day — "today" reports silently go empty.
        _engine = create_async_engine(
            get_settings().async_database_url,
            pool_pre_ping=True,
            connect_args={"server_settings": {"timezone": get_settings().device_timezone}},
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency — one session per request.

    Wave 1 §1: when PostgreSQL dies mid-request the connection is already gone,
    so the rollback that closing the session performs raises
    ConnectionDoesNotExistError and would replace the real error (or, worse,
    turn a failed sale into an unhandled 500 stack). The dead connection is
    discarded by the pool either way; closing must never mask the outcome.
    """
    session = get_session_factory()()
    try:
        yield session
    finally:
        try:
            await session.close()
        except Exception as exc:  # noqa: BLE001 - a dead socket cannot be rolled back
            logger.warning("session close after a lost connection failed: %s", exc)


async def reset_engine() -> None:
    """Dispose and rebuild the pool after a cluster-level restore."""

    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
