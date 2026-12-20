"""Database engine, transactions, and the audit-log append every state change goes through."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10, max_overflow=10)


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncConnection]:
    async with get_engine().begin() as conn:
        yield conn


async def audit(
    conn: AsyncConnection, actor: str, action: str, invoice_id: str | None, details: dict[str, Any] | None = None
) -> None:
    await conn.execute(
        text("SELECT audit_append(:actor, :action, :invoice, CAST(:details AS jsonb))"),
        {
            "actor": actor,
            "action": action,
            "invoice": invoice_id,
            "details": json.dumps(details or {}, default=str, sort_keys=True),
        },
    )


async def dispose_engine() -> None:
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
        get_engine.cache_clear()
