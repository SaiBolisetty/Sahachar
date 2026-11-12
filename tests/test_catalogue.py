"""Product pictures: kept only when the owner asks, shown on the Products screen and on the shared
price list, which becomes a catalogue; served through a signed link; replaced and removed cleanly."""
from __future__ import annotations

import base64
import dataclasses

import re

import httpx
import pytest
import pytest_asyncio

from channels.agent import Agent
from channels.web.app import create_app
from mcp_server import sharing
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
# Not a real picture, but the server never decodes one: it only keeps what the page sent.
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 600 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 400


def claim_of(path: str, secret: str) -> dict:
    """What a signed /f/ link says, so two links to the same file compare equal whatever second signed them."""
    return sharing.unsign(path[3:], secret) or {}


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("set_item", name="Gongura", price_inr=350, unit="kg")
    return call


async def files_of(app, seller_id) -> list[tuple[str, int]]:
    async with app.db.admin_tx() as conn:
        return [(r["mime"], r["size"]) for r in await conn.fetch(
            "select mime, size from files where seller_id = $1 order by created_at", seller_id)]


async def test_a_picture_is_kept_only_through_the_channel_and_hidden_from_the_model(app, brain, shop):
    declared = await Agent(app.settings, brain, FakeGenai([])).declarations()
    assert {"file_put", "file_get"}.isdisjoint(d.name for d in declared.function_declarations)
    bad = await shop("file_put", kind="product", mime="image/gif", data_b64=base64.b64encode(JPEG).decode())
    assert bad["status"] == "invalid" and "JPG, PNG or WebP" in bad["problems"][0]
    tiny = await shop("file_put", kind="product", mime="image/jpeg", data_b64=base64.b64encode(b"x" * 50).decode())
    assert tiny["status"] == "invalid"
    # the word "photo" with no photo in the message is a plain refusal, nothing is saved
    none = await shop("set_item", name="Avakaya", image="photo")
    assert none["status"] == "invalid" and "No photo came" in none["problems"][0]
    stray = await shop("set_item", name="Avakaya", image="00000000-0000-0000-0000-000000000000")
    assert stray["status"] == "not_found"


async def test_a_product_gets_its_picture_and_the_price_list_becomes_a_catalogue(app, shop):
    kept = await shop("file_put", kind="product", mime="image/jpeg", data_b64=base64.b64encode(JPEG).decode())
    assert kept["status"] == "done" and kept["size"] == len(JPEG)
    done = await shop("set_item", name="Avakaya", image=kept["file_id"])
    assert done["status"] == "done" and done["product"]["has_picture"] is True
    assert "picture for the price list" in done["summary"]

    listed = await shop("compute", kind="products")
    by_name = {p["name"]: p for p in listed["products"]}
    assert by_name["Avakaya"]["has_picture"] and not by_name["Gongura"]["has_picture"]
    assert "Gongura" in listed["note"] and "no picture yet" in listed["note"]
    shown = listed["_display"]["images"]
    assert list(shown) == [by_name["Avakaya"]["id"]] and shown[by_name["Avakaya"]["id"]].startswith("/f/")
    claim = sharing.unsign(shown[by_name["Avakaya"]["id"]][3:], app.settings.share_secret)
    assert claim["k"] == "file" and claim["s"] == str(shop.seller_id) and claim["f"].startswith(kept["file_id"])

    made = await shop("share_list", kind="price_list")
    assert made["share"]["preview"] == ["Avakaya · ₹400 / kg", "Gongura · ₹350 / kg"]      # the text is unchanged
    view = sharing.unsign(made["share"]["page"][3:], app.settings.share_secret)
    section = (await shop("view_data", view_id=view["v"]))["view"]["sections"][0]
    assert section["rows"] == [["Avakaya", "₹400 / kg"], ["Gongura", "₹350 / kg"]]
    assert section["images"][0].startswith("/f/") and section["images"][1] is None


async def test_the_picture_opens_by_its_signed_link_and_the_page_shows_the_catalogue(app, http, shop):
    listed = await shop("compute", kind="products")
    path = next(iter(listed["_display"]["images"].values()))
    picture = await http.get(path)
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg" and picture.content == JPEG
    assert "immutable" in picture.headers["cache-control"] and picture.headers["content-security-policy"] == "default-src 'none'"
    assert (await http.get(path[:-4] + "zzzz")).status_code == 404                              # altered
    assert (await http.get("/f/" + sharing.sign({"k": "view", "s": str(shop.seller_id), "f": "x"}, app.settings.share_secret))).status_code == 404

    share = (await shop("share_list", kind="price_list"))["share"]
    page = await http.get(share["page"])
    assert page.status_code == 200 and page.text.count("<script") == 1
    assert 'class="catalogue"' in page.text
    shown = re.search(r'<img src="/f/([^"]+)"', page.text)                                   # Avakaya's photo
    assert shown and claim_of("/f/" + shown.group(1), app.settings.share_secret)["f"] == claim_of(path, app.settings.share_secret)["f"]
    assert '<div class="nopic">G</div>' in page.text                                         # Gongura has none yet
    assert "₹400" in page.text and "/ kg" in page.text and "https://wa.me/" in page.text


async def test_the_products_screen_uploads_a_shrunk_picture_and_can_take_it_off(app, http, shop):
    before = await files_of(app, shop.seller_id)
    sent = await http.post("/api/office/picture", data={"seller_id": str(shop.seller_id), "item": "Gongura"},
                           files={"image": ("picture.jpg", PNG, "image/png")})
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["ok"] and body["text"] == "(Picture for Gongura)" and body["steps"][0]["tool"] == "set_item"
    assert (await files_of(app, shop.seller_id)) == before + [("image/png", len(PNG))]
    listed = await http.get("/api/office/products", params={"seller_id": str(shop.seller_id)})
    pictured = {p["name"]: p["has_picture"] for p in listed.json()["products"]}
    assert pictured == {"Avakaya": True, "Gongura": True} and "note" not in listed.json()

    # a new picture replaces the old one, and the old file goes
    again = await http.post("/api/office/picture", data={"seller_id": str(shop.seller_id), "item": "Gongura"},
                            files={"image": ("picture.jpg", JPEG, "image/jpeg")})
    assert again.status_code == 200
    assert (await files_of(app, shop.seller_id)) == before + [("image/jpeg", len(JPEG))]

    off = await http.post("/api/office/act", json={"seller_id": str(shop.seller_id), "action": "unpicture", "item": "Gongura"})
    assert off.status_code == 200 and off.json()["ok"]
    assert (await files_of(app, shop.seller_id)) == before
    assert {p["name"]: p["has_picture"] for p in (await http.get(
        "/api/office/products", params={"seller_id": str(shop.seller_id)})).json()["products"]}["Gongura"] is False

    rejected = await http.post("/api/office/picture", data={"seller_id": str(shop.seller_id), "item": "Gongura"},
                               files={"image": ("a.gif", JPEG, "image/gif")})
    assert rejected.status_code == 400
    heavy = await http.post("/api/office/picture", data={"seller_id": str(shop.seller_id), "item": "Gongura"},
                            files={"image": ("big.jpg", b"\xff" * 1_600_000, "image/jpeg")})
    assert heavy.status_code == 400 and "1.5 MB" in heavy.text


async def test_in_chat_the_photo_is_kept_only_when_the_owner_puts_it_on_a_product(app, brain, seller, monkeypatch):
    await brain.call("set_item", {"name": "Nimmakaya", "price_inr": 300, "unit": "kg", "confidence": 1.0}, seller_id=seller)
    before = await files_of(app, seller)
    script = [use("set_item", name="Nimmakaya", image="photo", confidence=0.95), say("Nimmakaya photo price list lo pettanu.\n")]
    agent = Agent(dataclasses.replace(app.settings, memory_pass=False), brain, FakeGenai(script))
    monkeypatch.setattr(agent, "read_photo", _no_reading)
    result = await agent.run_turn(seller, "idi nimmakaya photo", channel="test", image=(JPEG, "image/jpeg"))
    step = result["steps"][0]
    # Anything in a photo turn is checked with the owner first; the photo is already held for it.
    assert step["tool"] == "set_item" and step["status"] == "needs_confirmation"
    assert "read this from a photo" in " ".join(result["confirmations"][0]["why"])
    assert step["args"]["image"] != "photo"                                      # the tool got the stored file's id
    assert (await files_of(app, seller)) == before + [("image/jpeg", len(JPEG))]
    yes = await brain.call("confirm", {"proposal_id": result["confirmations"][0]["proposal_id"], "answer": "yes"}, seller_id=seller)
    assert yes["status"] == "done" and yes["product"]["has_picture"] is True

    # the same photo with no such request is read and dropped, as the consent text promises
    script = [say("Idi avakaya jar la undi. Price list lo pettala?\n")]
    agent = Agent(dataclasses.replace(app.settings, memory_pass=False), brain, FakeGenai(script))
    monkeypatch.setattr(agent, "read_photo", _no_reading)
    await agent.run_turn(seller, "", channel="test", image=(JPEG, "image/jpeg"))
    assert len(await files_of(app, seller)) == len(before) + 1


async def _no_reading(*_a, **_k):
    """Stands in for the model call that reads a photo (nothing here calls a model)."""
    return {"text": "A jar of pickle.", "tokens_in": 0, "tokens_out": 0, "ms": 0}
