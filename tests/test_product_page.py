"""A product's own page on the shop: several pictures in order (the first is the cover), a description,
both optional; the shop page carries them for its product sheet, opens it from a #p- link, and the one
script that runs is still the one the page's policy allows. Pictures here are stand-ins: the server never
decodes them, it only keeps what was sent."""
from __future__ import annotations

import base64
import re
import shutil
import subprocess

import httpx
import pytest
import pytest_asyncio

from channels.storefront import SCRIPT
from channels.web.app import create_app
from mcp_server import sharing
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
NODE = shutil.which("node")


def picture(n: int) -> str:
    return base64.b64encode(b"\xff\xd8\xff\xe0" + bytes([n]) * 600 + b"\xff\xd9").decode()


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


async def keep(call, n: int) -> str:
    return (await call("file_put", kind="product", mime="image/jpeg", data_b64=picture(n)))["file_id"]


async def photos_of(app, seller_id, name: str) -> tuple[list[str], str | None, str | None]:
    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow("select photos, image_file_id, description from items where seller_id = $1 and name = $2",
                                  seller_id, name)
    return [str(p) for p in row["photos"]], (str(row["image_file_id"]) if row["image_file_id"] else None), row["description"]


async def test_pictures_in_order_and_a_description(app, call):
    await call("set_item", name="Avakaya", price_inr=500, unit="kg")
    a, b, c = await keep(call, 1), await keep(call, 2), await keep(call, 3)
    done = await call("set_item", name="Avakaya", image=a, add_images=[b, c],
                      description="  Fresh Guntur mango,   home-made chilli powder.\nKeeps three months. ")
    assert done["status"] == "done" and "picture for the price list and 2 more" in done["summary"]
    photos, cover, about = await photos_of(app, call.seller_id, "Avakaya")
    assert [p[:8] for p in photos] == [a[:8], b[:8], c[:8]] and cover == photos[0]
    assert about == "Fresh Guntur mango, home-made chilli powder. Keeps three months."

    moved = await call("set_item", name="Avakaya", image=c)                    # one already kept becomes the cover
    assert "a new cover picture" in moved["summary"]
    photos, cover, _ = await photos_of(app, call.seller_id, "Avakaya")
    assert [p[:8] for p in photos] == [c[:8], a[:8], b[:8]] and cover == photos[0]

    gone = await call("set_item", name="Avakaya", remove_images=[a])
    assert gone["status"] == "done" and "1 picture off" in gone["summary"]
    async with app.db.admin_tx() as conn:                                      # its file is not kept any more
        assert not await conn.fetchval("select 1 from files where id::text like $1 || '%'", a[:8])

    many = [await keep(call, 10 + i) for i in range(5)]
    over = await call("set_item", name="Avakaya", add_images=many)
    assert over["status"] == "invalid" and "up to six" in over["problems"][0]

    listed = await call("compute", kind="products")
    mine = next(p for p in listed["products"] if p["name"] == "Avakaya")
    assert mine["pictures"] == 2 and mine["description"].startswith("Fresh Guntur")
    shown = listed["_display"]["photos"][mine["id"]]
    assert [s["id"][:8] for s in shown] == [c[:8], b[:8]] and all(s["url"].startswith("/f/") for s in shown)

    cleared = await call("set_item", name="Avakaya", description="")
    assert cleared["status"] == "done" and (await photos_of(app, call.seller_id, "Avakaya"))[2] is None
    await call("set_item", name="Avakaya", description="Fresh Guntur mango. Keeps three months.")


async def test_the_shop_page_carries_the_product_sheet(app, http, call):
    await call("set_item", name="Gongura", price_inr=600, unit="kg")             # nothing extra: no sheet for it
    share = (await call("share_list", kind="price_list"))["share"]
    view = sharing.unsign(share["page"][3:], app.settings.share_secret)
    item = next(i for i in (await call("view_data", view_id=view["v"]))["view"]["sections"][0]["items"] if i["name"] == "Avakaya")
    assert len(item["photos"]) == 2 and item["description"] == "Fresh Guntur mango. Keeps three months."

    page = await http.get(share["page"])
    assert page.status_code == 200
    html = page.text
    card = re.search(r'<article class="item"[^>]*data-pid="([^"]+)".*?</article>', html, re.S)
    assert card and card.group(1) == item["id"]
    assert card.group(0).count('<img src="/f/') == 3                          # the cover, and both in the sheet's template
    assert '<template class="pd">' in card.group(0) and "Fresh Guntur mango" in card.group(0)
    assert 'id="psheet"' in html and html.count('class="more"') == 1           # only Avakaya has details
    assert html.count("<script") == 1                                          # still the one allowed script


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
def test_the_shop_script_parses(tmp_path):
    (tmp_path / "shop.js").write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run([NODE, "--check", str(tmp_path / "shop.js")], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-400:]
