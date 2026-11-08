"""The web console's own routes, with a scripted model and no background worker."""
from __future__ import annotations

import json

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(loop_scope="session")
async def console(app, brain):
    """(http client, the scripted model) for a console wired to the test core."""
    fake = FakeGenai([])
    web = create_app(app.settings, brain, genai_client=fake, run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
            yield http, fake


async def stream(http: httpx.AsyncClient, path: str, **kwargs) -> list[dict]:
    response = await http.post(path, **kwargs)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


async def test_a_streamed_turn_ends_with_the_full_result(console, seller):
    http, fake = console
    fake.models.script += [use("remember_entity", name="Web Lakshmi", kind="customer", confidence=1.0),
                           say("Lakshmi ni save chesanu.\n", "Inkemaina?")]
    events = await stream(http, "/api/turn/stream", json={"seller_id": seller, "text": "Lakshmi ane customer undi"})
    assert [e["type"] for e in events] == ["working", "step", "line", "result", "final"]
    assert events[1]["tool"] == "remember_entity" and events[2]["text"] == "Lakshmi ni save chesanu."
    result = events[-1]["result"]
    assert result["reply"] == "Lakshmi ni save chesanu.\nInkemaina?" and result["turn_id"]
    assert [s["tool"] for s in result["steps"]] == ["remember_entity"]


async def test_when_the_model_is_down_the_owner_still_gets_an_answer(console, seller):
    http, fake = console            # the script is empty, so the model call itself fails
    events = await stream(http, "/api/turn/stream", json={"seller_id": seller, "text": "hello"})
    result = events[-1]["result"]
    assert events[-1]["type"] == "final" and "busy" in result["reply"]
    assert result["guard"]["error"] and result["turn_id"]          # the turn was closed and logged


async def test_what_was_saved_before_the_model_went_down_is_said(console, seller):
    http, fake = console
    fake.models.script += [use("remember_entity", name="Halfway Lakshmi", kind="customer", confidence=1.0)]
    events = await stream(http, "/api/turn/stream", json={"seller_id": seller, "text": "Lakshmi ane customer"})
    reply = events[-1]["result"]["reply"]
    assert "Halfway Lakshmi" in reply and "busy" in reply


async def test_a_bad_request_is_refused_before_any_streaming(console):
    http, _ = console
    assert (await http.post("/api/turn/stream", json={"seller_id": "x", "text": ""})).status_code == 422


async def test_warming_up_is_cheap_and_always_answers(console):
    http, _ = console
    assert (await http.post("/api/warm")).json() == {"status": "ok"}
    assert (await http.post("/api/warm")).json() == {"status": "ok"}
