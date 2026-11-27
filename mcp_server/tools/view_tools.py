"""Shared views: a list the owner hands to someone else as a link.

A price list for customers, a statement for one customer, the day's orders for a helper, what
is owed, what to make, what is in stock, or any list the assistant put together. The owner
asks in their own words; the assistant picks the kind; code builds the page.

A view built from the records keeps no figures of its own. It holds what to show and is drawn
again from the records every time someone opens it, so a price list link stays right after a
price changes. The owner can stop sharing at any moment, and every link runs out by itself.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..memory import _LINES_SQL
from ..policy import Plan, applier, figures, planner, submit
from ..refs import NOT_A_PARTY, pick_entity
from ..registry import SellerCtx, ToolProblem, tool
from ..sharing import rupee_amounts, sign, whatsapp_link
from ..util import clean_id, fold, inr, looks_like_id, sid
from .compute_tools import ComputeArgs, list_orders, pending, stock_on_hand, week_plan
from .files_tools import file_path
from .memory_tools import conf
from .share_tools import business_name, phone_of

ViewKind = Literal["price_list", "orders", "dues", "statement", "to_make", "stock", "custom"]
TITLES = {"price_list": "Price list", "orders": "Orders", "dues": "Money to collect", "statement": "Statement",
          "to_make": "To make", "stock": "Stock", "custom": "List"}
NOTHING = {"price_list": "No product has a price yet, so there is no price list to share.",
           "orders": "There are no such orders to share.", "dues": "Nobody owes anything, so there is nothing to share.",
           "statement": "There are no orders or payments for this person yet.",
           "to_make": "There is nothing to make in that period.", "stock": "No stock is recorded yet.",
           "custom": "Give the lines of the list."}
DAYS = {"price_list": 180, "statement": 30}     # how long a link works unless the owner says otherwise


def _section(rows: list[list[str]], columns: list[str] | None = None, heading: str | None = None,
             align: str = "", images: list[str | None] | None = None) -> dict[str, Any]:
    """Rows are text only. Pictures, when a list has them, ride beside the rows (one path or None
    per row), so the preview, the message text and the tests see the same plain rows as before."""
    out = {"heading": heading, "columns": columns, "rows": rows, "align": align}
    if images and any(images):
        out["images"] = images
    return out


async def build(sc: SellerCtx, kind: str, spec: dict[str, Any]) -> dict[str, Any]:
    """What a view shows right now: sections of rows and a few summary figures, all from the records."""
    c, tz = sc.conn, sc.now.tzinfo
    sections: list[dict[str, Any]] = []
    summary: list[list[str]] = []
    subtitle = None
    if kind == "price_list":
        rows = await c.fetch(
            "select i.name, i.unit, app.price_at(i.id) as price, i.image_file_id as picture, i.entity_id,"
            " i.photos, i.description from items i"
            " join entities e on e.id = i.entity_id"
            " where i.active and e.status = 'active' and app.price_at(i.id) is not null order by i.name")
        # With pictures, the page is a catalogue: the same rows, each with its photo.
        section = _section([[r["name"], f"{inr(r['price'])} / {r['unit']}"] for r in rows], ["Item", "Price"], align="lr",
                           images=[file_path(sc, r["picture"]) if r["picture"] else None for r in rows])
        # The page can take an order: each row carries the product's id, so a quantity can be sent back.
        # And what the product's own page shows, when the owner gave it: every picture and a description.
        section["items"] = [{"id": str(r["entity_id"]), "name": r["name"], "unit": r["unit"], "price_inr": str(r["price"]),
                             **({"photos": [file_path(sc, p) for p in r["photos"]]} if len(r["photos"] or []) > 1 else {}),
                             **({"description": r["description"]} if r["description"] else {})}
                            for r in rows]
        sections.append(section)
    elif kind == "orders":
        listed = await list_orders(sc, ComputeArgs(
            kind="orders", status=spec.get("status"), person=spec.get("person_id"),
            date_from=spec.get("date_from"), date_to=spec.get("date_to")))
        sections.append(_section(
            [[o["order"], o["customer"] or "", o["what"] or "", o["due"] or "", o["status"].replace("_", " "),
              inr(o["total_inr"]), inr(o["balance_inr"]) if o["balance_inr"] > 0 else "paid"] for o in listed["orders"]],
            ["Order", "Customer", "Items", "Due", "Status", "Total", "To collect"], align="lllllrr"))
        owed = sum((o["balance_inr"] for o in listed["orders"]), Decimal(0))
        summary = [["Orders", str(listed["count"])], ["To collect", inr(owed)]]
    elif kind == "dues":
        owed = await pending(sc, ComputeArgs(kind="pending"))
        sections.append(_section([[p["name"], inr(p["pending_inr"]), p["oldest"] or ""] for p in owed["by_person"]],
                                 ["Name", "Owes", "Since"], align="lrl"))
        summary = [["Total", inr(owed["total_pending_inr"])]]
    elif kind == "statement":
        person = spec["person_id"]
        orders = await c.fetch(
            f"select o.order_no, o.placed_at, o.total_inr, {_LINES_SQL} as lines from orders o"
            " where o.customer_entity_id = $1 and o.status <> 'cancelled' order by o.placed_at desc limit 60", person)
        paid = await c.fetch(
            "select occurred_at, amount_inr, method, direction, (select order_no from orders o where o.id = l.order_id)"
            " as order_no from ledger_live l where counterparty_entity_id = $1 order by occurred_at desc limit 60", person)
        if orders:
            sections.append(_section(
                [[f"{o['placed_at'].astimezone(tz):%d %b}", f"#{o['order_no']}", o["lines"] or "", inr(o["total_inr"])]
                 for o in orders], ["Date", "Order", "Items", "Amount"], "Orders", "lllr"))
        if paid:
            sections.append(_section(
                [[f"{p['occurred_at'].astimezone(tz):%d %b}", ("received" if p["direction"] == "in" else "returned") +
                  (f" by {p['method']}" if p["method"] else ""), f"#{p['order_no']}" if p["order_no"] else "advance",
                  inr(p["amount_inr"])] for p in paid], ["Date", "Payment", "For", "Amount"], "Payments", "lllr"))
        balance = await c.fetchval(
            "select coalesce(sum(balance_inr), 0) from order_balances where customer_entity_id = $1 and balance_inr > 0", person)
        got = sum((p["amount_inr"] if p["direction"] == "in" else -p["amount_inr"] for p in paid), Decimal(0))
        summary = [["Ordered", inr(sum((o["total_inr"] for o in orders), Decimal(0)))], ["Paid", inr(got)],
                   ["Balance", inr(balance)]]
        subtitle = spec.get("person_name")
    elif kind == "to_make":
        plan = await week_plan(sc, ComputeArgs(kind="week_plan", date_from=spec.get("date_from"), date_to=spec.get("date_to")))
        sections.append(_section([[p["product"], p["to_make"]] for p in plan["products"] if not p["to_make"].startswith("0 ")],
                                 ["Product", "To make"], align="lr"))
        subtitle = plan["from"] if plan["from"] == plan["to"] else f"{plan['from']} to {plan['to']}"
    elif kind == "stock":
        stock = await stock_on_hand(sc, ComputeArgs(kind="stock_on_hand"))
        sections.append(_section([[m["material"], m["in_stock"]] for m in stock["materials"]], ["Material", "In stock"], align="lr"))
    else:
        sections.append(_section([[line] for line in spec.get("lines") or []]))
    return {"kind": kind, "sections": sections, "summary": summary, "subtitle": subtitle,
            "count": sum(len(s["rows"]) for s in sections)}


def base_url(sc: SellerCtx) -> str:
    s = sc.app.settings
    return s.public_url or s.owner_url or f"http://{'127.0.0.1' if s.owner_host == '0.0.0.0' else s.owner_host}:{s.owner_port}"


def view_path(sc: SellerCtx, view_id: Any, seconds: float) -> str:
    token = sign({"k": "view", "s": str(sc.seller_id), "v": str(view_id)}, sc.app.settings.share_secret, life=max(int(seconds), 60))
    return "/v/" + token


class ShareListArgs(BaseModel):
    kind: ViewKind = Field(description=(
        "price_list: what is sold and for how much, for customers. "
        "statement: one person's orders, payments and balance, for that person. "
        "orders: a list of orders (open ones unless a status or dates are given), for a helper or delivery. "
        "dues: who owes how much. to_make: what to make in a period. stock: raw material in stock. "
        "custom: any other list; give its lines yourself."))
    title: str | None = Field(None, description="What the page is called. Leave empty for the usual title.")
    person: str | None = Field(None, description="statement: whose. orders: only this customer's.")
    status: str | None = Field(None, description="orders: a stage, 'open' or 'all'.")
    date_from: str | None = Field(None, description="orders, to_make: start of the period.")
    date_to: str | None = Field(None, description="orders, to_make: end of the period.")
    lines: list[str] = Field(default_factory=list, description="custom: the list, one thing per line, written out in full.")
    note: str | None = Field(None, description="One line shown under the title, such as how to order or till when it holds.")
    days: int | None = Field(None, ge=1, le=365, description="How many days the link should work. Leave empty for the usual.")
    accept_orders: bool | None = Field(None, description=(
        "price_list: false when customers should not place orders from the page (they can still message). "
        "Orders are taken by default and wait for the owner's yes."))
    add_to: str | None = Field(None, description=(
        "custom: to change a list of your own that is already shared, its id or title. `lines` are added to what "
        "is there and the same link shows the longer list. Nothing new is made."))
    remove: list[str] = Field(default_factory=list, description="With add_to: lines containing these words are taken off.")
    confidence: float = conf()


@planner("share_list", ShareListArgs)
async def plan_share_list(sc: SellerCtx, a: ShareListArgs) -> Plan:
    spec: dict[str, Any] = {}
    to = None
    if a.kind == "statement":
        if not a.person:
            raise ToolProblem("invalid", "A statement is for one person. Say whose it is.")
        to, _ = await pick_entity(sc, a.person, exclude=(*NOT_A_PARTY, "business"), what="customer", prefer_pending=True)
        spec.update(person_id=str(to["id"]), person_name=to["name"])
    elif a.kind == "orders":
        if a.person:
            who, _ = await pick_entity(sc, a.person, exclude=(*NOT_A_PARTY, "business"), what="customer")
            spec.update(person_id=str(who["id"]), person_name=who["name"])
        spec.update({k: v for k, v in (("status", a.status), ("date_from", a.date_from), ("date_to", a.date_to)) if v})
    elif a.kind == "to_make":
        spec.update({k: v for k, v in (("date_from", a.date_from), ("date_to", a.date_to)) if v})
    elif a.kind == "custom":
        spec["lines"] = [line.strip()[:240] for line in a.lines if line.strip()][:80]
    if a.kind == "price_list" and a.accept_orders is not None:
        spec["accept_orders"] = a.accept_orders
    earlier = None
    if a.add_to and a.kind == "custom":
        earlier = await own_list(sc, a.add_to)
        kept = [line for line in (earlier["spec"] or {}).get("lines") or []
                if not any(fold(word) and fold(word) in fold(line) for word in a.remove)]
        seen = {fold(line) for line in kept}
        spec["lines"] = (kept + [line for line in spec["lines"] if fold(line) not in seen])[:80]
    content = await build(sc, a.kind, spec)
    if not content["count"]:
        raise ToolProblem("invalid", NOTHING[a.kind])
    title = (a.title or (earlier["title"] if earlier else TITLES[a.kind] + (f": {to['name']}" if to else ""))).strip()[:80]
    notes: list[str] = []
    # A figure the assistant typed itself is not hidden, and not passed off as the owner's: it is flagged.
    typed = "\n".join(spec.get("lines") or []) + "\n" + (a.note or "")
    given, shown = await figures(sc)
    unknown = sorted(rupee_amounts(typed) - given - shown, key=float) if sc.turn_id is not None else []
    if unknown:
        notes.append(", ".join(inr(x) for x in unknown) + " in this list is the assistant's suggestion, not a figure "
                     "from the records. Tell the owner to check it before sharing.")
    days = a.days or DAYS.get(a.kind, 14)
    note = (a.note or "").strip()[:200] or None
    if earlier:
        return Plan("share_list", "low", f"Change the shared list: {title} (now {content['count']} lines, same link)", {
            "kind": "custom", "title": title, "spec": spec, "note": note or earlier["note"], "days": days,
            "check": [inr(x) for x in unknown], "to_id": None, "to_name": None, "change_id": str(earlier["id"]),
            "before": {"title": earlier["title"], "spec": earlier["spec"], "note": earlier["note"]},
        }, notes=notes)
    return Plan("share_list", "low", f"Share a link: {title} ({content['count']} lines, works for {days} days)", {
        "kind": a.kind, "title": title, "spec": spec, "note": note, "days": days,
        "check": [inr(x) for x in unknown], "to_id": str(to["id"]) if to else None, "to_name": to["name"] if to else None,
    }, notes=notes)


async def own_list(sc: SellerCtx, wanted: str) -> Any:
    """A list of the owner's own that is still being shared, by its id or its title."""
    rows = await sc.conn.fetch(
        "select id, title, spec, note from shared_views where kind = 'custom' and revoked_at is null"
        " and expires_at > now() order by created_at desc limit 40")
    wanted = (wanted or "").strip()
    if looks_like_id(wanted):
        rows = [r for r in rows if str(r["id"]).startswith(clean_id(wanted)[:8])]
    else:
        rows = [r for r in rows if fold(wanted) in fold(r["title"]) or fold(r["title"]) in fold(wanted)]
    if not rows:
        raise ToolProblem("not_found", "There is no such list of your own being shared. Leave add_to empty to make a new one.")
    return rows[0]


@applier("share_list")
async def apply_share_list(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    if d.get("change_id"):      # the same link, with the list changed
        row = await sc.conn.fetchrow(
            "update shared_views set title = $2, spec = $3, note = $4 where id = $1 returning id, expires_at,"
            " greatest(extract(epoch from expires_at - now()), 60)::int as seconds_left",
            d["change_id"], d["title"], d["spec"], d["note"])
        life = row["seconds_left"]
    else:
        row = await sc.conn.fetchrow(
            "insert into shared_views (seller_id, kind, title, spec, note, expires_at, source_event_id)"
            " values ($1, $2, $3, $4, $5, now() + $6, $7) returning id, expires_at",
            sc.seller_id, d["kind"], d["title"], d["spec"], d["note"], timedelta(days=d["days"]), sc.call_event_id)
        life = d["days"] * 86400
    content = await build(sc, d["kind"], d["spec"])
    path = view_path(sc, row["id"], life)
    url = base_url(sc) + path
    text = f"{business_name(sc)}: {d['title']}\n{url}"
    phone = await phone_of(sc, d["to_id"]) if d["to_id"] else None
    if d["to_id"]:
        sc.touch(d["to_id"])
    preview = [" · ".join(cell for cell in r if cell) for s in content["sections"] for r in s["rows"]][:5]
    return {"share": {
        "kind": "list", "view": sid(row["id"]), "title": d["title"], "url": url, "page": path, "text": text,
        "link": whatsapp_link(phone, text), "to": d["to_name"], "phone": phone, "preview": preview,
        "count": content["count"], "summary": content["summary"], "check": d["check"] or None,
        "works_until": f"{row['expires_at'].astimezone(sc.now.tzinfo):%d %b %Y}"}}


@tool(
    "share_list", model=ShareListArgs, kind="write",
    description="""Turn a list into a page the owner can share by link: the price list for customers, one
    customer's statement, the orders for a helper, who owes what, what to make, the stock, or any list you
    write out yourself. Lists built from the records stay current: the page is drawn from the records each
    time it is opened. The owner gets the link with a button that opens WhatsApp. Use it when the owner asks
    for a list, a link, a catalogue, a menu page or a statement to give to someone.""",
)
async def share_list(sc: SellerCtx, a: ShareListArgs) -> dict[str, Any]:
    return await submit(sc, await plan_share_list(sc, a), a.confidence, a)


class StopSharingArgs(BaseModel):
    view: str | None = Field(None, description="The link's id or its title. Leave empty for the last link shared.")
    confidence: float = conf()


@planner("stop_sharing", StopSharingArgs)
async def plan_stop_sharing(sc: SellerCtx, a: StopSharingArgs) -> Plan:
    rows = await sc.conn.fetch(
        "select id, title from shared_views where revoked_at is null and expires_at > now() order by created_at desc limit 40")
    wanted = (a.view or "").strip()
    if wanted and looks_like_id(wanted):
        rows = [r for r in rows if str(r["id"]).startswith(clean_id(wanted)[:8])]
    elif wanted:
        rows = [r for r in rows if fold(wanted) in fold(r["title"]) or fold(r["title"]) in fold(wanted)]
    if not rows:
        raise ToolProblem("not_found", "There is no such link being shared. compute(kind=shared) lists them.")
    return Plan("stop_sharing", "low", f"Stop sharing: {rows[0]['title']}", {"id": str(rows[0]["id"]), "title": rows[0]["title"]})


@applier("stop_sharing")
async def apply_stop_sharing(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    await sc.conn.execute("update shared_views set revoked_at = now() where id = $1 and revoked_at is null", d["id"])
    return {"stopped": d["title"]}


@tool(
    "stop_sharing", model=StopSharingArgs, kind="write",
    description="""Stop a shared link from working, when the owner no longer wants a list to be open to
    whoever has the link. With nothing named it stops the last one shared.""",
)
async def stop_sharing(sc: SellerCtx, a: StopSharingArgs) -> dict[str, Any]:
    return await submit(sc, await plan_stop_sharing(sc, a), a.confidence, a)


async def shared_links(sc: SellerCtx) -> dict[str, Any]:
    """The links this owner has shared, newest first, and whether each still works."""
    rows = await sc.conn.fetch(
        "select id, kind, title, created_at, expires_at, revoked_at, views, last_viewed_at,"
        " extract(epoch from expires_at - now()) as seconds_left from shared_views order by created_at desc limit 40")
    tz, out = sc.now.tzinfo, []
    for r in rows:
        working = r["revoked_at"] is None and r["seconds_left"] > 0
        path = view_path(sc, r["id"], float(r["seconds_left"])) if working else None
        out.append({
            "id": sid(r["id"]), "kind": r["kind"], "title": r["title"],
            "shared_on": f"{r['created_at'].astimezone(tz):%d %b}", "works_until": f"{r['expires_at'].astimezone(tz):%d %b %Y}",
            "state": "working" if working else ("stopped" if r["revoked_at"] else "ended"),
            "opened": r["views"], "page": path, "url": base_url(sc) + path if path else None})
    return {"count": len(out), "links": out}


class ViewArgs(BaseModel):
    view_id: str


@tool("view_data", model=ViewArgs, scope="ops", kind="read", log=False,
      description="Channel use: what a shared view shows right now, for the page opened from its signed link.")
async def view_data(sc: SellerCtx, a: ViewArgs) -> dict[str, Any]:
    row = await sc.conn.fetchrow(
        "update shared_views set views = views + 1, last_viewed_at = now() where id = $1 and revoked_at is null"
        " and expires_at > now() returning kind, title, spec, note", a.view_id)
    if row is None:
        return {"status": "gone"}
    content = await build(sc, row["kind"], row["spec"] or {})
    digits = "".join(ch for ch in sc.seller["phone"] or "" if ch.isdigit())
    shop, avail = None, None
    if row["kind"] == "price_list":
        from .customer_tools import shop_profile
        from .page_tools import availability
        shop = await shop_profile(sc)
        avail = await availability(sc)
        for section in content["sections"]:
            for item in section.get("items") or []:
                item["available"] = item["id"] not in avail["sold_out"]
                lim = (avail.get("items") or {}).get(item["id"])
                if lim:
                    item["limit"] = {k: v for k, v in lim.items() if not k.startswith("_")}
        await sc.conn.execute(
            "insert into events (seller_id, channel, kind, actor, thread_key, payload) values ($1, 'web', 'page_open', 'system', 'page', $2)",
            sc.seller_id, {"view_id": str(a.view_id)})
    return {"status": "ok", "view": {"shop": shop, "availability": avail,
        **content, "title": row["title"], "note": row["note"], "business": business_name(sc), "view_id": str(a.view_id),
        "updated": f"{sc.now:%d %b %Y, %I:%M %p}".replace(" 0", " "),
        # A price list is for customers: each item can be asked for on WhatsApp, at the business's own number,
        # or ordered on the page itself, which holds the order as a question for the owner.
        "order_phone": digits if row["kind"] == "price_list" and len(digits) >= 10 else None,
        "accept_orders": row["kind"] == "price_list" and (row["spec"] or {}).get("accept_orders") is not False}}
