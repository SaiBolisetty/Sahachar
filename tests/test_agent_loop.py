"""The assistant's loop with a scripted model: what the owner is shown while a reply is being
written, and that the amount guard still decides what reaches them."""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from channels.agent import Agent
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def turn(app, brain, seller, script, text="namaste"):
    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    agent = Agent(app.settings, brain, FakeGenai(script))
    result = await agent.run_turn(seller, text, channel="test", on_event=on_event)
    return result, events, agent


def shape(events: list[dict]) -> list[tuple[str, str]]:
    return [(e["type"], e.get("text") or e.get("tool") or "") for e in events]


async def test_reply_lines_are_shown_as_they_are_written(app, brain, seller):
    result, events, _ = await turn(app, brain, seller, [say("Pandaga ideas:\n1. Combo ", "packs.\n2. Samples", " ivvandi.")])
    # Finished lines go out at once. The last line has no newline yet, so it waits for the end.
    assert shape(events) == [("line", "Pandaga ideas:"), ("line", "1. Combo packs.")]
    assert result["reply"] == "Pandaga ideas:\n1. Combo packs.\n2. Samples ivvandi."
    assert "first_ms" in result["usage"]["timing"]


async def test_a_line_with_an_unknown_amount_is_never_shown(app, brain, seller):
    script = [say("Namaste.\n", "Lakshmi ₹999 ivvali.\n", "Anthe.\n"),   # 999 is in no record
              say("Namaste.\n", "Lakshmi ~₹999 ivvali ani anchana.\n")]
    result, events, _ = await turn(app, brain, seller, script)
    shown = [text for kind, text in shape(events) if kind == "line"]
    assert "Lakshmi ₹999 ivvali." not in shown and "Anthe." not in shown   # held from that line on
    # The first attempt's opening line was on screen, so the channel is told to clear it.
    assert shape(events)[:2] == [("line", "Namaste."), ("reset", "")]
    assert result["reply"].endswith("Lakshmi ~₹999 ivvali ani anchana.")
    assert result["guard"]["outcome"] == "rewritten" and result["guard"]["invented_amounts"] == ["999"]


async def test_tool_calls_are_announced_and_their_small_talk_is_not_the_reply(app, brain, seller):
    script = [say("Save chestunna.\n") + use("remember_entity", name="Streamed Lakshmi", kind="customer", confidence=1.0),
              say("Lakshmi ni save chesanu.")]
    result, events, agent = await turn(app, brain, seller, script, "Lakshmi ane customer undi")
    kinds = [kind for kind, _ in shape(events)]
    # "working": a tool is about to run. "result": the reply is complete.
    assert kinds == ["line", "reset", "working", "step", "result"]
    assert events[2]["tool"] == events[3]["tool"] == "remember_entity" and events[3]["status"] == "done"
    assert events[4]["result"]["reply"] == result["reply"] and result["noticed"] == []
    assert result["reply"] == "Lakshmi ni save chesanu."
    # The model's own record of its call goes back to it unchanged on the next call.
    second = agent.genai.models.calls[1]["contents"]
    assert second[1].role == "model" and any(p.function_call for p in second[1].parts)


async def test_no_listener_means_no_streaming_overhead(app, brain, seller):
    agent = Agent(app.settings, brain, FakeGenai([say("Sare.\n", "Anthe.")]))
    result = await agent.run_turn(seller, "ok", channel="test")
    assert result["reply"] == "Sare.\nAnthe." and "first_ms" not in result["usage"]["timing"]


async def test_a_slow_embedding_does_not_hold_the_turn(app, brain, seller, monkeypatch):
    async def slow(text: str, timeout: float = 8.0):
        await asyncio.sleep(1.5)
        return None

    monkeypatch.setattr(app.embedder, "embed", slow)
    monkeypatch.setattr(app, "settings", dataclasses.replace(app.settings, semantic_wait_ms=60))
    loop = asyncio.get_running_loop()
    began = loop.time()
    begin = await brain.call("turn_begin", {"text": "evaru entha ivvali"}, seller_id=seller, channel="test",
                             thread_key="slow-embed")
    assert loop.time() - began < 1.0      # the embedding takes 1.5 s; the turn did not wait for it
    assert begin["stats"]["meaning"] == "late"   # the turn went on with names only, and says so
    await asyncio.sleep(1.6)                     # let the abandoned call finish before the test ends


async def test_a_change_that_was_only_described_is_sent_back_to_be_made(app, brain, seller):
    """The model can say "added it to [id]" without calling the tool. That is not let through."""
    script = [say("Hostel rules link [49af4c26] lo inka rules add chesanu.\n"),          # described, not done
              use("share_list", kind="custom", title="Hostel rules", lines=["Gate closes at 10 PM", "No smoking"],
                  confidence=1.0),
              say("Hostel rules link ready, [49af4c26] lo rendu rules unnayi.\n")]
    result, _, agent = await turn(app, brain, seller, script, text="rules link lo inka konni add chey")
    assert result["guard"]["described_not_done"] is True
    assert [s["tool"] for s in result["steps"]] == ["share_list"] and result["steps"][0]["status"] == "done"
    assert "[49af4c26]" not in result["reply"] and "rendu rules unnayi" in result["reply"]   # an id never reaches the owner
    correction = agent.genai.models.calls[1]["contents"][-1].parts[0].text
    assert "you called no tool" in correction


async def test_an_id_beside_a_real_change_is_only_tidied_away(app, brain, seller):
    script = [use("remember_entity", name="Id Lakshmi", kind="customer", confidence=1.0),
              say("Lakshmi [1a2b3c4d] ni save chesanu.\n")]
    result, _, _ = await turn(app, brain, seller, script)
    assert result["reply"] == "Lakshmi ni save chesanu." and not (result["guard"] or {}).get("described_not_done")


async def test_saying_it_was_saved_with_no_tool_called_is_sent_back(app, brain, seller):
    script = [say("Hostel rules link ki inka konni restrictions add chesesanu:\n", "- No smoking\n"),   # nothing was called
              use("share_list", kind="custom", title="More rules", lines=["No smoking"], confidence=1.0),
              say("Link lo No smoking add chesanu.\n")]
    result, events, _ = await turn(app, brain, seller, script, text="inka konni yekkuva add chey")
    assert result["guard"]["described_not_done"] is True and [s["tool"] for s in result["steps"]] == ["share_list"]
    assert result["reply"] == "Link lo No smoking add chesanu."
    assert ("reset", "") in shape(events)                       # the first, untrue lines are cleared from the screen


async def test_talk_that_claims_nothing_is_not_held_up(app, brain, seller):
    script = [say("Pandaga ki konni ideas:\n", "1. Combo packs\n", "2. Free samples ivvandi\n", "Nenu add cheyyamantara?\n")]
    result, _, agent = await turn(app, brain, seller, script, text="pandaga ki ideas ivvu")
    assert len(agent.genai.models.calls) == 1 and not result["guard"]      # one model call, no second attempt
