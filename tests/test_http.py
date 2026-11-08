"""The same core over real Streamable HTTP: who may connect, what each identity sees, and
that a seller token can never reach another seller or the operations tools."""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest
import pytest_asyncio
import uvicorn

from channels.brain_client import Brain
from mcp_server.server import build_http_app
from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def http_url(app):
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_http_app(app), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


async def test_health_is_open_and_mcp_needs_a_token(http_url):
    async with httpx.AsyncClient() as client:
        assert (await client.get(f"{http_url}/health")).json()["ok"] is True
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        assert (await client.post(f"{http_url}/mcp", json=body)).status_code == 401
        wrong = await client.post(f"{http_url}/mcp", json=body, headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401 and "Bearer" in wrong.headers["www-authenticate"]


async def test_service_token_sees_everything_over_http(app, http_url, seller):
    service = Brain(url=f"{http_url}/mcp", token=app.settings.mcp_service_token)
    await service.start()
    try:
        names = {t.name for t in await service.tools(("business", "convenience", "ops"))}
        assert {"record_order", "turn_begin", "inspect_graph", "sellers_list"} <= names
        business = {t.name for t in await service.tools(("business",))}
        assert "turn_begin" not in business and "record_order" in business
        call = Caller(service, seller)
        added = await call("set_item", name="Lemon pickle 250g", price_inr=150)
        assert added["status"] == "done"
        graph = await call("inspect_graph")
        assert "Lemon pickle 250g" in {n["name"] for n in graph["nodes"]}
    finally:
        await service.stop()


async def test_seller_token_is_bound_to_one_seller_and_has_no_ops(app, brain, http_url, seller):
    other = await make_seller(brain, name="Lakshmi", business="Lakshmi Sweets")
    try:
        await Caller(brain, other)("remember_entity", kind="person", name="Padma")
        issued = await brain.call("token_issue", {"seller_id": seller, "label": "claude"})
        assert issued["token"].startswith("brn_")
        client = Brain(url=f"{http_url}/mcp", token=issued["token"])
        await client.start()
        try:
            names = {t.name for t in await client.tools(("business", "convenience", "ops"))}
            assert "record_order" in names and "get_today_plan" in names
            assert not names & {"turn_begin", "inspect_graph", "sellers_list", "token_issue", "jobs_claim_due"}
            # An ops tool is not merely hidden: calling it by name is refused.
            hidden = await client.call("inspect_graph", {})
            assert hidden["status"] == "error" and "unknown tool" in hidden["problems"][0]
            # It reads its own seller...
            mine = await client.call("recall", {"query": "Lemon pickle"})
            assert mine["found"] == 1
            # ...and naming another seller in metadata changes nothing.
            sneaky = await client.call("recall", {"query": "Padma"}, seller_id=other)
            assert sneaky["found"] == 0
            plan = await client.call("get_today_plan", {})
            assert plan["status"] == "ok" and "pending_money_inr" in plan
        finally:
            await client.stop()
        # A token for a deleted or unknown seller is refused at the door.
        async with httpx.AsyncClient() as raw:
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            bad = await raw.post(f"{http_url}/mcp", json=body, headers={"Authorization": "Bearer brn_fake"})
            assert bad.status_code == 401
    finally:
        await purge_seller(app, other)
