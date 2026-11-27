"""Asking to join from the front page, and the operator's answer: the form is checked and bounded,
the same number twice in a day is one request, approving makes the business and an invite that
works, and the message to send is in the person's own language with a WhatsApp link that opens it.
Every number here is a made-up test number; every row and business made here is removed again."""
from __future__ import annotations

import dataclasses
import secrets
from urllib.parse import unquote

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server.tools.interest_tools import ten_digits
from tests.conftest import purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


def a_number() -> str:
    return "9" + "".join(secrets.choice("0123456789") for _ in range(9))


@pytest_asyncio.fixture(loop_scope="session")
async def tidy(app):
    """Phones used by a test; their requests and any business made from them are removed afterwards."""
    phones: list[str] = []
    yield phones
    async with app.db.admin_tx() as conn:
        sellers = [r["id"] for r in await conn.fetch("select id from sellers where phone = any($1::text[])", ["+91" + p for p in phones])]
        await conn.execute("delete from interest_requests where phone = any($1::text[])", phones)
    for s in sellers:
        await purge_seller(app, str(s))


def form(phone: str, **more) -> dict:
    return {"name": "Padma", "business_name": "Padma Pickles", "trade": "pickles", "phone": phone, "city": "Guntur",
            "language": "te", "note": "orders on WhatsApp", "consent": True, **more}


@pytest.mark.filterwarnings("ignore")
def test_ten_digit_numbers():
    assert ten_digits("+91 98480 12345") == ten_digits("098480 12345") == ten_digits("9848012345") == "9848012345"
    assert ten_digits("12345") is None and ten_digits("5848012345") is None       # not a mobile number


async def test_the_form_is_checked(brain, tidy):
    phone = a_number(); tidy.append(phone)
    bad = await brain.call("interest_add", form("12345", consent=False, name="P"))
    assert bad["status"] == "invalid" and set(bad["fields"]) == {"phone", "consent", "name"}
    ok = await brain.call("interest_add", form(f"+91 {phone[:5]} {phone[5:]}", note="x\x00y   z" * 200))
    assert ok == {"status": "done", "again": False}
    again = await brain.call("interest_add", form(phone, business_name="Padma Foods"))
    assert again["again"] is True                                                        # one request, updated
    listed = await brain.call("interest_list", {"status": "new"})
    mine = [r for r in listed["requests"] if r["phone"] == phone]
    assert len(mine) == 1 and mine[0]["business_name"] == "Padma Foods" and len(mine[0]["note"]) <= 500
    assert "\x00" not in mine[0]["note"] and listed["counts"]["new"] >= 1


async def test_one_address_can_send_only_a_few(brain, tidy):
    key = "test-" + secrets.token_hex(8)
    results = []
    for _ in range(6):
        p = a_number(); tidy.append(p)
        results.append((await brain.call("interest_add", form(p, ip_hash=key)))["status"])
    assert results[:5] == ["done"] * 5 and results[5] == "busy"


async def test_approving_makes_the_business_and_an_invite_that_works(brain, tidy):
    phone = a_number(); tidy.append(phone)
    await brain.call("interest_add", form(phone))
    rid = next(r["id"] for r in (await brain.call("interest_list", {}))["requests"] if r["phone"] == phone)
    made = await brain.call("interest_decide", {"id": rid, "decision": "approve"})
    assert made["status"] == "done" and made["seller_id"] and "/join/" in made["link"]
    assert made["message"].startswith("నమస్కారం Padma గారూ!") and made["link"] in made["message"]   # their language
    assert made["whatsapp"].startswith(f"https://wa.me/91{phone}?text=") and unquote(made["whatsapp"].split("text=")[1]) == made["message"]
    joined = await brain.call("owner_join", {"invite": made["link"].rsplit("/", 1)[1], "pin": "482915"})
    assert joined["status"] == "done" and joined["seller"]["business_name"] == "Padma Pickles"
    again = await brain.call("interest_decide", {"id": rid, "decision": "invite_again"})
    assert again["seller_id"] == made["seller_id"] and again["link"] != made["link"]      # the same business, a new link
    row = next(r for r in (await brain.call("interest_list", {"status": "approved"}))["requests"] if r["id"] == rid)
    assert row["business_now"] == "Padma Pickles" and row["invited_at"]
    refused = await brain.call("interest_decide", {"id": rid, "decision": "decline"})
    assert refused["status"] == "invalid"                                                  # it is a business now


async def test_a_number_that_is_already_a_business_is_invited_not_duplicated(brain, tidy):
    phone = a_number(); tidy.append(phone)
    existing = (await brain.call("seller_create", {"phone": "+91" + phone, "display_name": "Padma", "business_name": "Old name",
                                                   "language": "en"}))["seller_id"]
    await brain.call("interest_add", form(phone, language="en"))
    rid = next(r["id"] for r in (await brain.call("interest_list", {}))["requests"] if r["phone"] == phone)
    assert next(r for r in (await brain.call("interest_list", {}))["requests"] if r["id"] == rid)["phone_taken"] is True
    made = await brain.call("interest_decide", {"id": rid, "decision": "approve"})
    assert made["seller_id"] == existing and made["message"].startswith("Hello Padma!")


async def test_declining(brain, tidy):
    phone = a_number(); tidy.append(phone)
    await brain.call("interest_add", form(phone, language="hi"))
    rid = next(r["id"] for r in (await brain.call("interest_list", {}))["requests"] if r["phone"] == phone)
    assert (await brain.call("interest_decide", {"id": rid, "decision": "decline"}))["state"] == "declined"
    assert any(r["id"] == rid for r in (await brain.call("interest_list", {"status": "declined"}))["requests"])


async def test_the_form_is_public_and_the_list_is_the_consoles(app, brain, tidy):
    base = "https://app.example.in"
    settings = dataclasses.replace(app.settings, public_url=base, owner_url=base)
    phone = a_number(); tidy.append(phone)
    owner = create_app(settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    async with owner.router.lifespan_context(owner):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=owner), base_url=base) as http:
            sent = await http.post("/api/interest", json=form(phone))
            assert sent.status_code == 200 and sent.json()["status"] == "done", sent.text     # nobody signed in
            robot = await http.post("/api/interest", json=form(a_number(), website="http://spam"))
            assert robot.json()["status"] == "done"                                           # thanked, not kept
            elsewhere = await http.post("/api/interest", json=form(a_number()), headers={"origin": "https://evil.example"})
            assert elsewhere.status_code == 403
            assert (await http.get("/api/leads")).status_code == 401                         # not for visitors
            page = await http.get("/?lang=hi")
            assert 'id="jform"' in page.text and "connect-src 'self'" in page.headers["content-security-policy"]
            assert "media-src 'self'" in page.headers["content-security-policy"]
    console = create_app(settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="console")
    async with console.router.lifespan_context(console):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=console), base_url="http://127.0.0.1:8610") as http:
            leads = (await http.get("/api/leads?status=new")).json()
            assert any(r["phone"] == phone for r in leads["requests"])
            assert (await http.get("/interested")).status_code == 200
    async with app.db.admin_tx() as conn:
        assert not await conn.fetchval("select 1 from interest_requests where city = 'Guntur' and note like '%spam%'")
