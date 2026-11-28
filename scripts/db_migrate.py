"""Apply supabase/migrations/*.sql, in order, to the database in DATABASE_ADMIN_URL.

Tracks what has run in public.schema_migrations, so it is safe to run repeatedly.
Also makes sure the application login role exists: it is a member of app_worker and
does NOT bypass row-level security, which is what the API connects as.

Usage:  .venv/Scripts/python scripts/db_migrate.py [--create-database]
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

import asyncpg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_server.config import get_settings  # noqa: E402


def login_role(app_user: str, admin_user: str) -> str:
    """The role to make for the application's login. Behind Supabase's pooler a user is written
    `role.<project ref>`; the role in the database has no such suffix."""
    if "." in admin_user:
        suffix = admin_user.split(".", 1)[1]
        if app_user.endswith("." + suffix):
            return app_user[: -len(suffix) - 1]
    return app_user


async def create_database(admin_url: str) -> None:
    """Make the database named in the admin URL if it is not there yet (a second app on the same
    Postgres, such as the public demo). Connects to the server's own `postgres` database to do it."""
    url = urlparse(admin_url)
    name = unquote(url.path.lstrip("/"))
    if not name or not name.replace("_", "").isalnum():
        raise SystemExit(f"refusing to create a database called {name!r}")
    conn = await asyncpg.connect(url._replace(path="/postgres").geturl())
    try:
        if not await conn.fetchval("select 1 from pg_database where datname = $1", name):
            await conn.execute(f'create database "{name}"')
            print(f"  + database {name}")
    finally:
        await conn.close()


async def main() -> int:
    settings = get_settings()
    if "--create-database" in sys.argv[1:]:
        await create_database(settings.database_admin_url)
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

        app, admin = urlparse(settings.database_url), urlparse(settings.database_admin_url)
        if app.username and app.username != admin.username:
            role, password = login_role(app.username, admin.username or ""), unquote(app.password or "")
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
