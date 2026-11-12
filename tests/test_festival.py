"""The festival plan reads last year's festival week from the records, sets it against what the shop can
make in a week now, names last year's buyers who have gone quiet, and forecasts nothing."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_last_years_festival_week_against_this_years_limits(app, brain):
    seller = await make_seller(brain, language="te")
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", daily_capacity=2, confidence=1.0)
        await shop("set_item", name="Magaya", price_inr=450, unit="kg", confidence=1.0)
        for n in ("Ravi", "Lakshmi"):
            await shop("remember_entity", kind="customer", name=n, confidence=1.0)
        a = await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 10}], confidence=1.0)
        b = await shop("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 6}, {"item": "Magaya", "qty": 2}], confidence=1.0)
        # Both were Sankranti week orders last January.
        when = datetime(2026, 1, 12, 10, 0, tzinfo=timezone.utc)
        async with app.db.seller_tx(seller) as conn:
            await conn.execute("update orders set placed_at = $1, due_at = $1", when)

        plan = await shop("festival_plan", festival="sankranti")
        assert plan["festival"] == "Sankranti" and plan["date"] == "2027-01-15"
        ly = plan["last_year"]
        assert ly["orders"] == 2 and float(ly["value_inr"]) == 7300 and ly["customers"] == 2
        by = {p["name"]: p for p in plan["products"]}
        assert by["Avakaya"]["last_year"] == "16 kg" and by["Avakaya"]["per_week"] == "14 kg" and by["Avakaya"].get("short")
        assert by["Magaya"]["per_week"] is None and not by["Magaya"].get("short")     # no limit said: nothing assumed
        assert set(plan["tell"]["quiet_buyers"]) == {"Ravi", "Lakshmi"}
        assert "Sankranti" in plan["says"] and "Avakaya" in plan["says"]

        today = await shop("compute", kind="today_plan")
        assert today["festival"] is None or today["festival"]["days"] <= 60
    finally:
        await purge_seller(app, seller)


async def test_a_new_business_is_told_there_is_no_history(app, brain):
    seller = await make_seller(brain)
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Laddu", price_inr=500, unit="kg", confidence=1.0)
        plan = await shop("festival_plan", festival="Diwali")
        assert plan["has_history"] is False and "no record" in plan["says"]
    finally:
        await purge_seller(app, seller)
