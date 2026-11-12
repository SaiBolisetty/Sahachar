"""Products say what a customer sees today; Stock opens with what today's and tomorrow's orders are short of."""
from __future__ import annotations

import pytest

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_products_carry_todays_state_and_stock_its_shortfall(app, brain):
    seller = await make_seller(brain)
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", daily_capacity=4, confidence=1.0)
        await shop("set_item", name="Magaya", price_inr=450, unit="kg", lead_days=1, confidence=1.0)
        await shop("set_item", name="Nimmakaya", price_inr=350, unit="kg", confidence=1.0)
        await shop("set_recipe", item="Avakaya", yield_qty=1, materials=[{"material": "aava pindi", "qty": 0.3, "unit": "kg"}],
                   confidence=1.0)
        await shop("record_stock_move", material="aava pindi", qty=0.5, unit="kg", direction="in", confidence=1.0)
        await shop("remember_entity", kind="customer", name="Ravi", confidence=1.0)
        await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}], due="today", confidence=1.0)

        by = {p["name"]: p for p in (await shop("compute", kind="products"))["products"]}
        assert by["Avakaya"]["today"] == {"state": "left", "left": "1 kg", "of": "4 kg"}
        assert by["Magaya"]["today"]["state"] == "notice" and by["Nimmakaya"]["today"] is None

        stock = await shop("compute", kind="stock_on_hand")
        [short] = stock["short"]
        assert short["material"].lower() == "aava pindi" and short["to_buy"] != "0 kg"
    finally:
        await purge_seller(app, seller)
