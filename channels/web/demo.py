"""A made-up business that anyone may open without signing in, to see the app with no keys set.

Only when DEMO_MODE is on (the one-command Docker start switches it on). Then the front address
does not show the public page to a visitor: it signs them in to "Padma Pickles", a business
with products, customers, a few orders and a payment, and lands them on its main screen.
Whatever needs a model key says so on screen; everything kept in the records works.

Never switch this on where real owners sign in: the demo's PIN is in this file.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from mcp_server.config import Settings

from .owner import COOKIE

logger = logging.getLogger("channels")
PHONE, HELPER_PHONE = "+919900000001", "9900000002"
PIN = "246810"          # for the made-up business only


def switched_on(env: dict[str, str] | None = None) -> bool:
    if env is None:
        from mcp_server.config import _merged_env

        env = _merged_env()
    return (env.get("DEMO_MODE") or "").strip().lower() in ("1", "true", "yes", "on")


async def seed(brain: Any, *, phone: str = PHONE, helper_phone: str = HELPER_PHONE,
               records: bool = True) -> dict[str, Any]:
    """Make the demo business. Returns its id and a helper's sign-in link. `records` adds a few
    orders and a payment, so that the screens have something on them."""
    made = await brain.call("seller_create", {"phone": phone, "display_name": "Padma",
                                              "business_name": "Padma Pickles", "language": "te"})
    if made.get("status") != "done":
        raise RuntimeError(f"the demo business could not be made: {made.get('problems') or made}")
    seller = made["seller_id"]

    async def do(tool: str, **args: Any) -> dict[str, Any]:
        result = await brain.call(tool, args, seller_id=seller)
        if result.get("status") not in ("done", "ok"):
            logger.warning("demo: %s %s: %s", tool, args.get("name", ""), result.get("problems") or result.get("status"))
        return result

    for name, price in (("Avakaya", 400), ("Gongura", 700), ("Magaya", 450), ("Tomato pickle", 300)):
        await do("set_item", name=name, price_inr=price, unit="kg", confidence=1.0)
    for name in ("Lakshmi", "Ravi", "Sai Kumar", "Sai Teja", "Sunitha"):
        await do("remember_entity", kind="customer", name=name, confidence=1.0)
    await do("remember_entity", kind="supplier", name="Venkatesh Traders", confidence=1.0)
    if records:
        await do("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}], confidence=1.0)
        await do("record_order", customer="Sunitha", lines=[{"item": "Gongura", "qty": 1}, {"item": "Magaya", "qty": 2}],
                 confidence=1.0)
        await do("record_money", direction="in", amount_inr=500, counterparty="Ravi", method="upi", confidence=1.0)
        await do("record_money", direction="out", amount_inr=1800, counterparty="Venkatesh Traders", category="purchase",
                 confidence=1.0)
    helper = await do("helper_invite", name="Kumar", phone=helper_phone, powers=["orders"])
    return {"seller_id": seller, "helper_link": helper.get("link")}


def install(app: FastAPI, svc: Any, settings: Settings) -> None:
    """`/demo` signs the visitor in to the demo business, making it on the first visit."""
    secure = (settings.owner_url or "").startswith("https://")

    async def session() -> str:
        core = svc.core         # the service's own connection: nobody is signed in yet
        known = await core.call("owner_login", {"phone": PHONE, "pin": PIN, "user_agent": "demo"})
        if known.get("status") == "done":
            return known["session"]
        listed = (await core.call("sellers_list", {})).get("sellers") or []
        seller = next((s["id"] for s in listed if s.get("phone") == PHONE), None)
        if seller is None:
            seller = (await seed(core))["seller_id"]
        invite = (await core.call("owner_invite", {"seller_id": seller}))["invite"]
        joined = await core.call("owner_join", {"invite": invite, "pin": PIN, "user_agent": "demo"})
        if joined.get("status") != "done":
            raise RuntimeError(f"the demo business could not be opened: {joined.get('problems') or joined}")
        await core.call("owner_consent", {"language": "en"}, seller_id=seller)     # made-up data only
        return joined["session"]

    @app.get("/demo", include_in_schema=False)
    async def demo(to: str = "") -> RedirectResponse:
        # /demo?to=live opens the live voice page straight away. Only that one place: never a free address.
        response = RedirectResponse("/live" if to == "live" and getattr(app.state, "live", False) else "/",
                                    status_code=303)
        response.set_cookie(COOKIE, await session(), max_age=7 * 86400, httponly=True, secure=secure,
                            samesite="lax", path="/")
        return response

    app.state.demo = True
