"""Database access.

Two pools:
  app   - the application login (no BYPASSRLS). Every piece of per-seller work runs in a
          transaction that first binds app.seller_id, so row-level security does the isolation.
  admin - used only for things that are not scoped to one seller: onboarding, listing sellers
          for the dev console, and claiming due jobs for the scheduler.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import AsyncIterator
from uuid import UUID

import asyncpg

from .config import Settings


async def _init_connection(conn: asyncpg.Connection) -> None:
    for typename in ("json", "jsonb"):
        await conn.set_type_codec(
            typename,
            encoder=lambda v: json.dumps(v, ensure_ascii=False, default=str),
            decoder=json.loads,
            schema="pg_catalog",
        )


class Database:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.app: asyncpg.Pool | None = None
        self.admin: asyncpg.Pool | None = None

    async def start(self) -> None:
        self.app = await asyncpg.create_pool(
            self._settings.database_url, min_size=1, max_size=10, init=_init_connection
        )
        self.admin = await asyncpg.create_pool(
            self._settings.database_admin_url, min_size=1, max_size=3, init=_init_connection
        )

    async def stop(self) -> None:
        for pool in (self.app, self.admin):
            if pool is not None:
                await pool.close()
        self.app = self.admin = None

    @asynccontextmanager
    async def seller_tx(self, seller_id: UUID | str) -> AsyncIterator[asyncpg.Connection]:
        """A transaction bound to one seller. RLS hides every other seller's rows."""
        assert self.app is not None, "Database.start() was not called"
        async with self.app.acquire() as conn:
            async with conn.transaction():
                await conn.execute("select set_config('app.seller_id', $1, true)", str(seller_id))
                yield conn

    @asynccontextmanager
    async def admin_tx(self) -> AsyncIterator[asyncpg.Connection]:
        assert self.admin is not None, "Database.start() was not called"
        async with self.admin.acquire() as conn:
            async with conn.transaction():
                yield conn


def vec(values: list[float]) -> str:
    """pgvector literal. Use in SQL as $n::text::vector."""
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
