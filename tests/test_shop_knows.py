"""What it knows about the shop: every detail is something the owner said once; what customers see is marked,
and what is worth telling comes with a sentence to say."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_it_lists_what_was_said_and_what_is_missing(app, brain):
    seller = await make_seller(brain)
    shop = Caller(brain, seller)
    try:
        await shop("remember_fact", subject="business", predicate="hours", value="9am to 8pm, closed Sunday", confidence=1.0)
        await shop("remember_fact", subject="business", predicate="order_cutoff", value="6 pm", confidence=1.0)
        knows = await shop("shop_knows")
        by = {f["key"]: f for f in knows["facts"]}
        assert by["hours"]["value"] == "9am to 8pm, closed Sunday" and by["hours"]["on_page"] is True
        assert by["order_cutoff"]["on_page"] is False
        assert {"address", "upi_id", "business_type"} <= set(knows["missing"]) and "hours" not in knows["missing"]
    finally:
        await purge_seller(app, seller)


def test_the_more_screen_opens_it():
    static = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"
    js = (static / "office.js").read_text(encoding="utf-8")
    assert "async function about()" in js and '"shared", "about",' in js and 'draft(t("about.say." + key))' in js
    assert 'id="i-about"' in (static / "chat.html").read_text(encoding="utf-8")
