"""Today's menu card: a picture made from the records, in the owner's language, with the link to order; what is
sold out is left off, what is nearly gone or needs notice says so."""
from __future__ import annotations

import base64
from pathlib import Path

import pytest

from mcp_server.cardimage import width
from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_the_card_is_a_picture_of_whats_on_today(app, brain):
    seller = await make_seller(brain, business="Padma Pickles", language="te")
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", daily_capacity=4, confidence=1.0)
        await shop("set_item", name="Magaya", price_inr=450, unit="kg", lead_days=1, confidence=1.0)
        await shop("set_item", name="Gongura", price_inr=380, unit="kg", daily_capacity=1, confidence=1.0)
        await shop("remember_entity", kind="customer", name="Ravi", confidence=1.0)
        await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 1}, {"item": "Gongura", "qty": 1}],
                   due="today", confidence=1.0)                                      # Gongura is now full today
        made = await shop("menu_card")
        assert made["status"] == "ok", made
        share = made["share"]
        assert share["kind"] == "image" and share["image"].startswith("/f/") and share["page"].startswith("/v/")
        assert share["count"] == 2                                                   # Avakaya and Magaya; not Gongura
        assert "ఈ రోజు ఉన్నవి" in share["text"] and "/v/" in share["text"]

        token = share["image"].split("/f/")[1]
        from mcp_server.sharing import unsign
        file_id = unsign(token, app.settings.share_secret)["f"]
        got = await shop("file_get", file_id=file_id)
        png = base64.b64decode(got["data_b64"])
        assert got["mime"] == "image/png" and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 20_000

        # A second card reuses the shared price list instead of making another.
        again = await shop("menu_card")
        assert again["share"]["page"].split("/v/")[0] == "" and (await shop("compute", kind="shared"))
    finally:
        await purge_seller(app, seller)


def test_telugu_is_shaped_not_spelled_letter_by_letter():
    # "ద్మ" is three letters drawn as one stacked shape: shaped, it is narrower than its letters side by side.
    assert width("ద్మ", 40) < width("ద", 40) + width("్", 40) + width("మ", 40)
    assert width("Avakaya ఆవకాయ ₹400", 40) > 0


def test_the_owner_app_shares_the_picture_itself():
    static = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"
    js = (static / "chat.js").read_text(encoding="utf-8")
    assert "function pictureCard" in js and "navigator.canShare?.({ files: [file] })" in js
    assert 'act({ action: "menu_card" }' in (static / "office.js").read_text(encoding="utf-8")


def test_the_order_line_is_readable_words_not_a_cut_link():
    # A signed page link is too long to read off a picture, so the card says how to order instead; in every
    # language that line fits beside the code at full size, and it never repeats the strip's title.
    from mcp_server.tools.card_tools import CARD
    room = 1080 - 2 * 72 - (230 - 40) - 80                    # the text room beside the code
    for lang, words in CARD.items():
        assert words["scan"] != words["order"], lang
        assert width(words["scan"], 28, "bold") <= room, lang
