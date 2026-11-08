"""The morning brief: when it is due, what it says, and that the figures in it are the
records' own even after the model has put it into words."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from channels.agent import Agent
from mcp_server.tools.brief_tools import brief_time, is_due
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
IST = ZoneInfo("Asia/Kolkata")


def at(hour: int, minute: int = 0, day: int = 6) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=IST)


def test_the_owner_chooses_the_time_by_saying_so():
    assert brief_time(None, 8) == time(8)
    assert brief_time("07:30", 8) == time(7, 30) and brief_time("6 pm", 8) == time(18)
    assert brief_time("on", 8) == time(8) and brief_time("12 am", 8) == time(0)
    assert brief_time("off", 8) is None and brief_time("vaddu", 8) is None


def test_once_a_day_in_the_morning_and_only_for_owners_who_are_around():
    yesterday = at(9, day=5)
    assert is_due(at(8, 5), time(8), yesterday, None)
    assert not is_due(at(7, 59), time(8), yesterday, None)                  # not yet
    assert not is_due(at(12, 30), time(8), yesterday, None)                 # too late to call it a morning note
    assert not is_due(at(8, 5), time(8), yesterday, at(8, 1))               # already sent today
    assert is_due(at(8, 5), time(8), yesterday, at(8, 1, day=5))            # yesterday's does not count
    assert not is_due(at(8, 5), None, yesterday, None)                      # the owner said stop
    assert not is_due(at(8, 5), time(8), None, None)                        # has never written
    assert not is_due(at(8, 5), time(8), at(9, day=5) - timedelta(days=20), None)   # stopped using it


async def test_nothing_to_say_means_nothing_is_sent(app, brain, call):
    built = await call("brief_build")
    assert built["empty"] and built["lines"] == []
    agent = Agent(app.settings, brain, FakeGenai([], plain=["should never be used"]))
    assert await agent.brief(call.seller_id) == {"sent": False, "reason": "nothing to say today"}
    assert agent.genai.models.plain_calls == []


async def test_the_lines_come_from_the_records(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="today")
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", order="1")
    await call("schedule_commitment", kind="todo", title="Ramesh ki call cheyali")     # no time: any time today
    text = "\n".join((await call("brief_build"))["lines"])
    assert "Orders due today (1): #1 Lakshmi: 2 x Avakaya, ₹500 still to collect" in text
    assert "Reminders and tasks today (1): Ramesh ki call cheyali" in text
    assert "Money to collect: ₹500 from 1 person: Lakshmi ₹500" in text
    assert "To make today: 2 kg Avakaya" in text


async def test_the_model_words_it_and_it_joins_the_conversation(app, brain, call):
    wording = "Namaste Sai garu!\nEe roju Lakshmi gari order #1 ivvali, inka ₹500 ravali.\nRamesh ki call cheyali."
    agent = Agent(app.settings, brain, FakeGenai([], plain=[wording]))
    brief = await agent.brief(call.seller_id)
    assert brief["sent"] and brief["text"] == wording and brief["written_by"] == "model"
    asked = agent.genai.models.plain_calls[0]
    assert "₹500 still to collect" in asked["contents"] and "Latin letters" in asked["config"].system_instruction
    # It is in the web conversation, so "remind the second one" has something to refer to.
    context = (await brain.call("turn_begin", {"text": "sare"}, seller_id=call.seller_id, channel="web",
                                thread_key=f"web:{call.seller_id}"))["context"]
    assert "Namaste Sai garu!" in context
    polled = await brain.call("notifications_poll", {}, seller_id=call.seller_id)
    assert [n["type"] for n in polled["notifications"] if n["text"] == wording] == ["brief_sent"]


async def test_wording_that_adds_a_figure_is_replaced_by_the_plain_lines(app, brain, call):
    agent = Agent(app.settings, brain, FakeGenai([], plain=["Namaste! Lakshmi ₹900 ivvali."]))     # 900 is in no record
    brief = await agent.brief(call.seller_id, keep=False)
    assert brief["written_by"] == "code" and "₹500" in brief["text"] and "₹900" not in brief["text"]
    estimate = Agent(app.settings, brain, FakeGenai([], plain=["Lakshmi ~₹500 ivvachu."]))         # a brief has no guesses
    assert (await estimate.brief(call.seller_id, keep=False))["written_by"] == "code"


async def test_with_no_model_the_owner_still_gets_the_plain_lines(app, brain, call):
    brief = await Agent(app.settings, brain, None).brief(call.seller_id, keep=False)
    assert brief["sent"] and brief["written_by"] == "code" and brief["text"].startswith("Orders due today")


async def test_a_preview_leaves_no_trace_and_a_real_one_is_logged_once(app, brain, call):
    before = len((await brain.call("notifications_poll", {}, seller_id=call.seller_id))["notifications"])
    agent = Agent(app.settings, brain, FakeGenai([], plain=["Preview matrame.", "Namaste, idi asalu brief."]))
    await agent.brief(call.seller_id, keep=False)
    assert len((await brain.call("notifications_poll", {}, seller_id=call.seller_id))["notifications"]) == before
    await agent.brief(call.seller_id)
    assert len((await brain.call("notifications_poll", {}, seller_id=call.seller_id))["notifications"]) == before + 1


async def test_the_scheduler_is_told_who_is_due(brain):
    due = await brain.call("brief_due", {})
    assert due["status"] == "ok" and isinstance(due["sellers"], list)
