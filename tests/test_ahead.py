"""One step ahead: a reminder keeps the numbers its time was worked out from, and code moves it
when one of them changes. The owner says "four more joined" or "another bag came"; nobody has to
remember that the ration reminder rested on ten people and one bag."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from mcp_server.tools.time_tools import settle_time

pytestmark = pytest.mark.asyncio(loop_scope="session")
IST = ZoneInfo("Asia/Kolkata")


async def reminder(app, call, title_part: str) -> dict:
    async with app.db.seller_tx(call.seller_id) as conn:
        row = await conn.fetchrow(
            "select id, title, remind_at, rests_on, scale_of, scale_count, uses, lead_seconds from commitments"
            " where title ilike $1 order by created_at desc limit 1", f"%{title_part}%")
    return dict(row)


async def context(call) -> str:
    """What the assistant is shown before it answers a message."""
    return (await call("turn_begin", text="hello"))["context"]


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def mess(app, call):
    """A hostel mess: rice and potato on hand, said to last ten people five days."""
    assert (await call("record_stock_move", material="Rice", qty=25, unit="kg", direction="count"))["status"] == "done"
    assert (await call("record_stock_move", material="Potato", qty=25, unit="kg", direction="count"))["status"] == "done"
    made = await call("schedule_commitment", title="Ration aipotundi", when="+5d",
                      rests_on="25 kg rice and 25 kg potato feed 10 people for 5 days",
                      count=10, count_of="people eating", lasts_days=5, stock=["Rice", "Potato"])
    assert made["status"] == "done", made
    return call, made


async def test_a_worked_out_time_lands_on_an_hour_a_person_can_act_on():
    now = datetime(2026, 11, 6, 15, 0, tzinfo=IST)
    at = lambda day, hour, minute=0: datetime(2026, 11, day, hour, minute, tzinfo=IST)     # noqa: E731
    assert settle_time(at(10, 0, 42), now, 9) == at(9, 18)         # just past midnight: the evening before
    assert settle_time(at(10, 7, 6), now, 9) == at(10, 9)          # early morning: that morning
    assert settle_time(at(10, 13, 0), now, 9) == at(10, 9)         # midday: not pushed five hours later
    assert settle_time(at(10, 16, 0), now, 9) == at(10, 18)
    assert settle_time(at(10, 22, 30), now, 9) == at(10, 18)
    assert settle_time(at(6, 10, 0), now, 9) == at(6, 16)          # already behind us: an hour from now, not the past


async def test_counting_stock_sets_the_level(call):
    first = await call("record_stock_move", material="Oil", qty=5, unit="litre", direction="count")
    assert first["status"] == "done" and first["stock"]["on_hand"] == "5 litre"
    again = await call("record_stock_move", material="Oil", qty=2, unit="litre", direction="count")
    assert again["stock"]["on_hand"] == "2 litre" and "the records said 5 litre" in again["summary"]
    same = await call("record_stock_move", material="Oil", qty=2, unit="litre", direction="count")
    assert same["status"] == "done" and same["stock"]["on_hand"] == "2 litre"
    stock = {m["material"]: m["in_stock"] for m in (await call("compute", kind="stock_on_hand"))["materials"]}
    assert stock["Oil"] == "2 litre"


async def test_a_reminder_keeps_what_it_rests_on(app, mess):
    call, made = mess
    told = made["reminder"]
    assert told["rests_on"].startswith("25 kg rice") and len(told["moves_by_itself_with"]) == 3
    saved = await reminder(app, call, "Ration")
    assert saved["scale_of"] == "people_eating" and saved["scale_count"] == 10
    assert {u["name"]: round(u["per_day"], 2) for u in saved["uses"]} == {"Rice": 5.0, "Potato": 5.0}
    # the count is now a fact about the business, so a later change has something to change
    seen = await context(call)
    assert "people_eating=10" in seen and "RESTING ON NUMBERS" in seen and "Ration aipotundi" in seen
    assert "Moves by itself when Rice stock is recorded" in seen and "STOCK ON HAND" in seen and "Rice 25 kg" in seen
    listed = (await call("compute", kind="reminders"))["reminders"]
    assert [r["rests_on"] for r in listed if r["title"] == "Ration aipotundi"] == [told["rests_on"]]


async def test_more_people_bring_it_forward_and_the_owner_is_told(app, mess):
    call, _ = mess
    before = (await reminder(app, call, "Ration"))["remind_at"]
    joined = await call("remember_fact", subject="business", predicate="people_eating", value="14")
    assert joined["status"] == "done" and len(joined["moved"]) == 1, joined
    assert joined["moved"][0]["reminder"] == "Ration aipotundi" and "from 10 to 14" in joined["moved"][0]["because"]
    assert "now comes sooner" in " ".join(joined["notes"])
    after = await reminder(app, call, "Ration")
    assert timedelta(days=1) <= before - after["remind_at"] <= timedelta(days=2)      # 5 days for 10 is about 3.6 for 14
    assert after["scale_count"] == 14 and round(after["uses"][0]["per_day"], 2) == 7.0
    # the line the owner reads says what has changed since it was written
    assert after["rests_on"] == ("25 kg rice and 25 kg potato feed 10 people for 5 days"
                                 " Since then: people eating went from 10 to 14")
    assert after["remind_at"].astimezone(IST).hour in (9, 18)
    async with app.db.seller_tx(call.seller_id) as conn:      # the phone is told at the new time, once
        jobs = await conn.fetch("select run_at from scheduled_jobs where commitment_id = $1 and status = 'queued'", after["id"])
    assert [j["run_at"] for j in jobs] == [after["remind_at"]]


async def test_more_of_one_thing_does_not_help_while_the_other_runs_out(app, mess):
    call, _ = mess
    before = (await reminder(app, call, "Ration"))["remind_at"]
    rice = await call("record_stock_move", material="Rice", qty=25, unit="kg", direction="in")
    assert rice["status"] == "done" and "moved" not in rice
    assert "Potato still runs out then" in " ".join(rice["notes"])
    assert (await reminder(app, call, "Ration"))["remind_at"] == before
    potato = await call("record_stock_move", material="Potato", qty=25, unit="kg", direction="in")
    assert potato["moved"][0]["reminder"] == "Ration aipotundi" and "came in" in potato["moved"][0]["because"]
    after = (await reminder(app, call, "Ration"))["remind_at"]
    assert timedelta(days=3) <= after - before <= timedelta(days=4)                   # 25 kg at 7 kg a day


async def test_undo_takes_the_stock_and_the_move_back(app, mess):
    call, _ = mess
    before = (await reminder(app, call, "Ration"))["remind_at"]
    await call("record_stock_move", material="Rice", qty=7, unit="kg", direction="out", reason="wastage")
    await call("record_stock_move", material="Potato", qty=7, unit="kg", direction="out", reason="wastage")
    assert (await reminder(app, call, "Ration"))["remind_at"] < before                 # a day's worth less of each
    assert (await call("undo_last"))["status"] == "done"                               # the potato comes back
    assert "7 kg of Rice went out" in (await reminder(app, call, "Ration"))["rests_on"]
    assert (await call("undo_last"))["status"] == "done"                               # and the rice
    back = await reminder(app, call, "Ration")
    assert back["remind_at"] == before and "went out" not in back["rests_on"] and "came in" in back["rests_on"]


async def test_a_time_that_only_scales_with_a_count(app, call):
    made = await call("schedule_commitment", title="Machine service", when="+6d",
                      rests_on="2 machines running, service after 6 days of use", count=2, count_of="machines running")
    assert made["status"] == "done"
    before = (await reminder(app, call, "Machine service"))["remind_at"]
    more = await call("remember_fact", subject="business", predicate="machines_running", value="3")
    assert more["moved"][0]["reminder"] == "Machine service"
    after = await reminder(app, call, "Machine service")
    assert timedelta(days=1, hours=12) <= before - after["remind_at"] <= timedelta(days=2, hours=12)   # two thirds of the time
    assert (await call("undo_last"))["status"] == "done"
    assert (await reminder(app, call, "Machine service"))["remind_at"] == before
    same = await call("remember_fact", subject="business", predicate="business_type", value="tailoring")
    assert "moved" not in same                                                          # words move nothing


async def test_moved_by_hand_it_keeps_following(app, call):
    await call("record_stock_move", material="Sugar", qty=10, unit="kg", direction="count")
    await call("schedule_commitment", title="Sugar aipotundi", when="+4d", rests_on="10 kg sugar lasts 5 days",
               lasts_days=5, stock=["Sugar"])
    moved = await call("update_commitment", commitment="Sugar aipotundi", when="+2d", rests_on="using more: 10 kg lasts 3 days")
    assert moved["status"] == "done"
    saved = await reminder(app, call, "Sugar")
    assert saved["rests_on"] == "using more: 10 kg lasts 3 days"
    more = await call("record_stock_move", material="Sugar", qty=4, unit="kg", direction="in")     # two days' worth
    assert more["moved"][0]["reminder"] == "Sugar aipotundi"
    assert timedelta(days=1, hours=12) <= (await reminder(app, call, "Sugar"))["remind_at"] - saved["remind_at"] <= timedelta(days=2, hours=12)


async def test_a_reminder_in_words_only_is_handed_back_to_be_worked_out(call):
    await call("record_stock_move", material="Maida", qty=10, unit="kg", direction="count")
    await call("schedule_commitment", title="Maida order pettali", when="+3d", rests_on="10 kg maida, about 3 kg a day")
    more = await call("record_stock_move", material="Maida", qty=10, unit="kg", direction="in")
    assert "moved" not in more and [r["reminder"] for r in more["recheck"]] == ["Maida order pettali"]


async def test_a_list_of_ones_own_is_added_to_in_place(app, call):
    made = await call("share_list", kind="custom", title="Hostel rules", lines=["Gate closes at 10 PM", "No visitors in rooms"])
    first = made["share"]
    more = await call("share_list", kind="custom", add_to="hostel rules",
                      lines=["No smoking", "gate closes at 10 pm", "Rent by the 5th"], remove=["visitors"])
    assert more["status"] == "done" and more["share"]["view"] == first["view"] and more["share"]["count"] == 3
    assert "same link" in more["summary"]
    async with app.db.seller_tx(call.seller_id) as conn:
        links = await conn.fetch("select id from shared_views where title = 'Hostel rules'")
    assert len(links) == 1                                                  # nothing new was made
    whole = str(links[0]["id"])
    shown = (await call("view_data", view_id=whole))["view"]               # one line gone, two new, the repeat left out
    assert [r[0] for r in shown["sections"][0]["rows"]] == ["Gate closes at 10 PM", "No smoking", "Rent by the 5th"]
    assert "LINKS SHARED" in await context(call)
    assert (await call("undo_last"))["status"] == "done"
    back = (await call("view_data", view_id=whole))["view"]
    assert [r[0] for r in back["sections"][0]["rows"]] == ["Gate closes at 10 PM", "No visitors in rooms"]
    assert (await call("share_list", kind="custom", add_to="no such list", lines=["x"]))["status"] == "not_found"


async def test_a_huge_quantity_is_questioned_on_a_change_as_on_a_new_order(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="tomorrow")
    grown = await call("update_order", order="1", set_quantities=[{"item": "Avakaya", "qty": 80}])
    assert grown["status"] == "needs_confirmation" and "large quantity" in " ".join(grown["why"])
    assert (await call("update_order", order="1", set_quantities=[{"item": "Avakaya", "qty": 3}]))["status"] == "done"


async def test_what_is_still_to_collect_about_someone_new(app, call):
    first = await call("remember_entity", kind="tenant", name="Ravi")
    assert "still_needed" not in first and "details_complete" not in first        # the business has no list yet
    await call("remember_fact", subject="business", predicate="details_for_tenant",
               value="phone, id_proof, room, joining_date, advance")
    kiran = await call("remember_entity", kind="tenant", name="Kiran", attributes={"room_type": "single share"})
    assert kiran["still_needed"] == ["phone", "id_proof", "joining_date", "advance"]   # the room is known already
    seen = await context(call)
    assert "DETAILS STILL TO COLLECT" in seen and "Kiran" in seen and "Ravi" in seen
    named = (await call("turn_begin", text="Kiran gurinchi cheppu"))["context"]
    assert "STILL TO COLLECT (ask for these, save each under the same word): phone, id_proof, joining_date, advance" in named

    assert (await call("remember_fact", subject="Kiran", predicate="id_proof", value="Aadhaar seen"))["still_needed"] == [
        "phone", "joining_date", "advance"]
    phoned = await call("remember_entity", kind="tenant", name="Kiran", phone="98765 43210", ref=kiran["node"]["id"])
    assert phoned["still_needed"] == ["joining_date", "advance"]
    await call("remember_fact", subject="Kiran", predicate="joining_date", value="6 Nov")
    asked = await call("record_money", direction="in", amount_inr=5000, counterparty="Kiran")
    if asked["status"] == "needs_confirmation":                                    # an advance is checked with the owner
        await call("confirm", proposal_id=asked["proposal_id"], answer="yes")
    people = {p["name"]: p for p in (await call("compute", kind="people"))["people"]}
    assert people["Kiran"]["still_needed"] == []                                   # everything is in
    assert people["Ravi"]["still_needed"] == ["phone", "id_proof", "room", "joining_date", "advance"]
    assert people["Lakshmi"]["still_needed"] == []                                 # no list is kept for customers
    skipped = await call("remember_fact", subject="Ravi", predicate="id_proof", value="not needed")
    assert "id_proof" not in skipped["still_needed"]
    done = await call("remember_fact", subject="Kiran", predicate="likes", value="less spice")
    assert done.get("details_complete") is True


async def test_however_someone_is_saved_their_role_is_found(app, brain):
    """The model saves a new tenant in more than one way. Each way ends with the role on the person."""
    from tests.conftest import Caller, make_seller, purge_seller
    seller = await make_seller(brain, business="Role Hostel")
    call = Caller(brain, seller)
    try:
        # no list yet: someone who joins makes the assistant write one, a customer does not
        joined = await call("remember_entity", kind="tenant", name="Asha")
        assert "details_for_tenant" in joined["no_list_yet"]
        assert "no_list_yet" not in await call("remember_entity", kind="customer", name="Buyer")
        await call("remember_fact", subject="business", predicate="details_for_tenant", value="phone, id_proof")

        await call("remember_entity", kind="person", name="Bala")                 # saved plainly, role said as a fact
        told = await call("remember_fact", subject="Bala", predicate="role", value="tenant")
        assert told["still_needed"] == ["phone", "id_proof"]
        linked = await call("link", source="Chitra", source_kind="person", relation="tenant_of", target="business")
        assert linked["still_needed"] == ["phone", "id_proof"]
        await call("remember_entity", kind="customer", name="Deepa")              # assumed a customer, then corrected
        fixed = await call("remember_fact", subject="Deepa", predicate="role", value="tenant")
        assert fixed["still_needed"] == ["phone", "id_proof"]
        people = {p["name"]: (p["role"], p["still_needed"]) for p in (await call("compute", kind="people"))["people"]}
        assert people["Asha"] == people["Bala"] == people["Chitra"] == people["Deepa"] == ("tenant", ["phone", "id_proof"])
        assert people["Buyer"] == ("customer", [])
    finally:
        await purge_seller(app, seller)


async def test_a_phone_said_as_a_fact_lands_on_the_person(call):
    await call("remember_entity", kind="person", name="Phone Prasad")
    await call("remember_fact", subject="Phone Prasad", predicate="phone", value="98765 43210")
    people = {p["name"]: p["phone"] for p in (await call("compute", kind="people"))["people"]}
    assert people["Phone Prasad"] and people["Phone Prasad"].endswith("9876543210")      # WhatsApp links can use it
