"""The owner's sign-in: an invite, a PIN of their own, a session per device, and what happens
to people who guess. The PINs here are test values for throwaway businesses."""
from __future__ import annotations

import secrets

import asyncpg
import pytest
import pytest_asyncio

from mcp_server import sharing
from tests.conftest import purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")
PIN, OTHER_PIN = "482915", "730164"


@pytest_asyncio.fixture(loop_scope="session")
async def owner(app, brain):
    """(seller id, phone digits) of a fresh business with nobody signed in."""
    phone = "9195" + "".join(secrets.choice("0123456789") for _ in range(8))
    seller = (await brain.call("seller_create", {"phone": "+" + phone, "display_name": "Sai",
                                                 "business_name": "Sai Pickles", "language": "te"}))["seller_id"]
    yield seller, phone
    await purge_seller(app, seller)


async def join(brain, seller: str, pin: str = PIN) -> dict:
    invite = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]
    return await brain.call("owner_join", {"invite": invite, "pin": pin, "user_agent": "pytest"})


async def test_an_invite_sets_the_pin_and_signs_the_owner_in_once(app, brain, owner):
    seller, _ = owner
    made = await brain.call("owner_invite", {"seller_id": seller})
    assert made["status"] == "done" and made["link"].endswith("/join/" + made["invite"])
    assert (await brain.call("owner_join", {"invite": made["invite"], "pin": "123456"}))["status"] == "invalid"   # a run
    assert (await brain.call("owner_join", {"invite": made["invite"], "pin": "4829"}))["status"] == "invalid"     # too short
    joined = await brain.call("owner_join", {"invite": made["invite"], "pin": PIN})
    assert joined["status"] == "done" and joined["seller"]["business_name"] == "Sai Pickles"
    who = await brain.call("owner_session", {"session": joined["session"]})
    assert who["status"] == "ok" and who["seller"]["id"] == seller
    again = await brain.call("owner_join", {"invite": made["invite"], "pin": OTHER_PIN})
    assert again["status"] == "invalid" and "already been used" in again["problems"][0]
    forged = sharing.sign({"k": "join", "s": seller, "n": "guess"}, "not-the-server-secret")
    assert (await brain.call("owner_join", {"invite": forged, "pin": PIN}))["status"] == "invalid"
    wrong_nonce = sharing.sign({"k": "join", "s": seller, "n": "guess"}, app.settings.share_secret)
    assert (await brain.call("owner_join", {"invite": wrong_nonce, "pin": PIN}))["status"] == "invalid"


async def test_signing_in_with_the_phone_number_and_the_pin(brain, owner):
    seller, phone = owner
    await join(brain, seller)
    for spelling in ("+" + phone, phone[2:], f"+91 {phone[2:7]} {phone[7:]}"):
        ok = await brain.call("owner_login", {"phone": spelling, "pin": PIN})
        assert ok["status"] == "done" and ok["seller"]["id"] == seller, spelling
    wrong = await brain.call("owner_login", {"phone": phone, "pin": OTHER_PIN})
    nobody = await brain.call("owner_login", {"phone": "919000000000", "pin": PIN})
    assert wrong["status"] == nobody["status"] == "invalid" and wrong["problems"] == nobody["problems"]   # tells nothing apart


async def test_guessing_locks_the_door_for_a_while(brain, owner):
    seller, phone = owner
    await join(brain, seller)
    for _ in range(5):
        assert (await brain.call("owner_login", {"phone": phone, "pin": OTHER_PIN}))["status"] == "invalid"
    locked = await brain.call("owner_login", {"phone": phone, "pin": PIN})          # even the right PIN now waits
    assert locked["status"] == "locked" and "fifteen minutes" in locked["problems"][0]
    fresh = await join(brain, seller, OTHER_PIN)                                    # whoever runs the service can reset it
    assert fresh["status"] == "done"
    assert (await brain.call("owner_login", {"phone": phone, "pin": OTHER_PIN}))["status"] == "done"


async def test_a_new_pin_signs_every_device_out_and_logout_ends_one(brain, owner):
    seller, phone = owner
    first = (await join(brain, seller))["session"]
    second = (await brain.call("owner_login", {"phone": phone, "pin": PIN}))["session"]
    await brain.call("owner_logout", {"session": second})
    assert (await brain.call("owner_session", {"session": second}))["status"] == "not_found"
    assert (await brain.call("owner_session", {"session": first}))["status"] == "ok"
    await join(brain, seller, OTHER_PIN)
    assert (await brain.call("owner_session", {"session": first}))["status"] == "not_found"
    assert (await brain.call("owner_session", {"session": "made-up"}))["status"] == "not_found"


async def test_push_subscriptions_are_kept_per_business_and_dead_ones_dropped(brain, owner):
    seller, _ = owner
    sub = {"seller_id": seller, "endpoint": "https://fcm.googleapis.com/fcm/send/abc", "p256dh": "key", "auth": "secret"}
    for elsewhere in ("http://fcm.googleapis.com/fcm/send/abc", "https://internal.example/hook", "https://evilfcm.googleapis.com.example/x"):
        assert (await brain.call("push_subscribe", {**sub, "endpoint": elsewhere}))["status"] == "invalid", elsewhere
    assert (await brain.call("push_subscribe", sub))["status"] == "done"
    assert (await brain.call("push_subscribe", sub))["status"] == "done"            # the same browser again: still one
    targets = (await brain.call("push_targets", {"seller_id": seller}))["targets"]
    assert targets == [{"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "p256dh": "key", "auth": "secret"}]
    await brain.call("push_result", {"endpoint": sub["endpoint"], "ok": False, "gone": True})
    assert (await brain.call("push_targets", {"seller_id": seller}))["targets"] == []


async def test_the_application_role_cannot_read_any_of_it(app, owner):
    seller, _ = owner
    for table in ("owner_logins", "owner_sessions", "push_subscriptions"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with app.db.seller_tx(seller) as conn:
                await conn.fetch(f"select * from {table}")
