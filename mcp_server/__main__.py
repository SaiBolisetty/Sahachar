"""Run the core on its own.

  python -m mcp_server            stdio, for a local MCP host (Claude Desktop, Claude Code).
                                  Bind it to one business with BRAIN_SELLER=<seller id or phone>.
  python -m mcp_server --http     Streamable HTTP on MCP_HOST:MCP_PORT at /mcp.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .config import get_settings
from .registry import Identity
from .server import build_http_app, build_server
from .state import AppState


async def run_stdio() -> None:
    from mcp.server.stdio import stdio_server

    settings = get_settings()
    app = await AppState.create(settings)
    try:
        if not settings.stdio_seller:
            raise SystemExit("Set BRAIN_SELLER to a seller id or phone number to run over stdio.")
        async with app.db.admin_tx() as conn:
            seller_id = await conn.fetchval(
                "select id from sellers where id::text = $1 or phone = $1", settings.stdio_seller)
        if seller_id is None:
            raise SystemExit(f"No seller matches BRAIN_SELLER={settings.stdio_seller}")
        app.local_identity = Identity(kind="seller", seller_id=seller_id, label="stdio")
        server = build_server(app)
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await app.close()


async def run_http() -> None:
    import uvicorn

    settings = get_settings()
    app = await AppState.create(settings)
    try:
        config = uvicorn.Config(build_http_app(app), host=settings.mcp_host, port=settings.mcp_port, log_level="info")
        print(f"Business Brain MCP at http://{settings.mcp_host}:{settings.mcp_port}/mcp", file=sys.stderr)
        await uvicorn.Server(config).serve()
    finally:
        await app.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Business Brain MCP server")
    parser.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(run_http() if args.http else run_stdio())


if __name__ == "__main__":
    main()
