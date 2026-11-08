"""Apply supabase/migrations/*.sql, in order, to the database in DATABASE_ADMIN_URL.

Tracks what has run in public.schema_migrations, so it is safe to run repeatedly.
Also makes sure the application login role exists: it is a member of app_worker and
does NOT bypass row-level security, which is what the API connects as.

Usage:  .venv/Scripts/python scripts/db_migrate.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from urllib.parse import urlparse

import asyncpg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_server.config import get_settings  # noqa: E402


async def main() -> int:
    settings = get_settings()
    conn = await asyncpg.connect(settings.database_admin_url)
    try:
        await conn.execute(
            "create table if not exists public.schema_migrations ("
            " name text primary key, applied_at timestamptz not null default now())"
        )
        done = {r["name"] for r in await conn.fetch("select name from public.schema_migrations")}
        files = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
        for f in files:
            if f.name in done:
                print(f"  = {f.name} (already applied)")
                continue
            async with conn.transaction():
                await conn.execute(f.read_text(encoding="utf-8"))
                await conn.execute("insert into public.schema_migrations (name) values ($1)", f.name)
            print(f"  + {f.name}")

        app = urlparse(settings.database_url)
        if app.username and app.username != urlparse(settings.database_admin_url).username:
            role, password = app.username, app.password or ""
            exists = await conn.fetchval("select 1 from pg_roles where rolname = $1", role)
            quoted_pw = "'" + password.replace("'", "''") + "'"
            if not exists:
                await conn.execute(f'create role "{role}" login password {quoted_pw} nobypassrls')
                print(f"  + role {role}")
            else:
                await conn.execute(f'alter role "{role}" login password {quoted_pw} nobypassrls')
            await conn.execute(f'grant app_worker to "{role}"')
        print("database is up to date")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
