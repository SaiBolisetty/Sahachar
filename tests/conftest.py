"""Shared fixtures. Tests run against the dev database (docker compose up -d) through the
real MCP layer, in-process. No model or speech API is called here."""
from __future__ import annotations

import dataclasses
import os
import secrets
from typing import Any

import pytest_asyncio

from channels.brain_client import Brain
from mcp_server.server import build_server
from mcp_server.state import AppState

# Tests never open a live voice session with a real model, whatever this machine's .env has switched on.
# A test that needs the live routes installs them itself, with a stand-in for the model.
os.environ["LIVE_VOICE"] = "0"
os.environ["DEMO_MODE"] = "0"       # nor is any test app open to whoever asks, unless the test says so


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def app():
    state = await AppState.create()
    # Tests must not depend on, or pay for, live embeddings or a live chat model.
    state.embedder._client = None
    state.chat = None
    # Nor on which chat model this machine's .env happens to have switched on.
    state.settings = dataclasses.replace(state.settings, ai_provider="google", web_lookup=True, google_maps_api_key=None)
    yield state
    await state.close()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def brain(app):
    b = Brain(server=build_server(app))
    await b.start()
    yield b
    await b.stop()


async def make_seller(brain: Brain, name: str = "Sai", business: str = "Sai Pickles", language: str = "te") -> str:
    phone = "+9199" + "".join(secrets.choice("0123456789") for _ in range(8))
    created = await brain.call("seller_create", {
        "phone": phone, "display_name": name, "business_name": business, "language": language})
    assert created["status"] == "done", created
    return created["seller_id"]


async def purge_seller(app: AppState, seller_id: str) -> None:
    async with app.db.admin_tx() as conn:
        await conn.execute("select set_config('app.allow_purge', 'on', true)")
        await conn.execute("delete from sellers where id = $1", seller_id)


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def seller(app, brain):
    seller_id = await make_seller(brain)
    yield seller_id
    await purge_seller(app, seller_id)


class Caller:
    """call(tool, **args) for one seller."""

    def __init__(self, brain: Brain, seller_id: str) -> None:
        self.brain, self.seller_id = brain, seller_id

    async def __call__(self, tool: str, _turn: str | None = None, **args: Any) -> dict[str, Any]:
        return await self.brain.call(tool, args, seller_id=self.seller_id, turn_id=_turn, channel="test",
                                     thread_key="test")


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def call(brain, seller):
    return Caller(brain, seller)
