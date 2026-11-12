"""Things the owner forwards: a message with the customer's chat one tap away, a payment
reminder whose amount and payment details come from the records, and a bill.

These tools save nothing. They hand the channel something to show: a card with a button.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from ..gst import financial_year, inside, invoice_label, rate_of, state_of, valid_fssai, valid_gstin
from ..policy import figures
from ..refs import NOT_A_PARTY, pick_entity, pick_order
from ..registry import SellerCtx, ToolProblem, tool
from ..sharing import bill_text, rupee_amounts, sign, upi_link, whatsapp_link
from ..util import inr, jsonable, number_key, qty_str

_UPI_ID = re.compile(r"^[\w.\-]{2,}@[A-Za-z][\w.\-]*$")


async def upi_id(sc: SellerCtx) -> str | None:
    """The owner's UPI id, if they have told the assistant: a fact on the business."""
    value = await sc.conn.fetchval(
        "select object_value from facts where subject_entity_id = $1 and predicate ilike 'upi%'"
        " and valid_to is null order by valid_from desc limit 1", sc.business_entity_id)
    value = str(value).strip() if value is not None else ""
    return value if _UPI_ID.match(value) else None


async def phone_of(sc: SellerCtx, entity_id: Any) -> str | None:
    phone = await sc.conn.fetchval("select phone from entities where id = $1", entity_id)
    digits = "".join(ch for ch in phone or "" if ch.isdigit())
    return ("91" + digits if len(digits) == 10 else digits) or None


def business_name(sc: SellerCtx) -> str:
    return sc.seller["business_name"] or sc.seller["display_name"]


class ShareArgs(BaseModel):
    text: str = Field(min_length=1, max_length=3000, description=(
        "The message, written out in full exactly as the customer should read it, in the language the owner "
        "wants. No placeholders such as [name]."))
    to: str | None = Field(None, description=(
        "Who it is for, when it is for one person: name or id. Leave empty for a message to many: an offer, "
        "a menu, a status."))
    ask_payment: bool = Field(False, description=(
        "True for a payment reminder. What this person owes and the owner's payment details are added from "
        "the records under your text. Do not type the amount or a UPI id yourself."))


@tool(
    "share_message", model=ShareArgs, kind="read",
    description="""Hand the owner a message to forward to a customer or to many: an order is ready, a
    payment reminder, a festival offer, tomorrow's menu. The owner gets a button that opens WhatsApp with
    the message typed in, to the right person when their number is known. Use it whenever the owner wants
    something written for someone else. Nothing is sent: the owner sends it.""",
)
async def share_message(sc: SellerCtx, a: ShareArgs) -> dict[str, Any]:
    notes: list[str] = []
    person, phone = None, None
    if a.to:
        person, assumption = await pick_entity(
            sc, a.to, exclude=(*NOT_A_PARTY, "business"), what="person", required=False, prefer_pending=a.ask_payment)
        if assumption:
            notes.append(assumption)
        if person is None:
            notes.append(f"I do not know {a.to.strip()}, so the owner picks the contact in WhatsApp.")
        else:
            sc.touch(person["id"])
            phone = await phone_of(sc, person["id"])
            if phone is None:
                notes.append(f"No phone number is saved for {person['name']}, so the owner picks the contact in WhatsApp.")

    text = a.text.strip()
    given, shown = await figures(sc)
    unknown = (rupee_amounts(text) - given - shown) if sc.turn_id is not None else set()
    payment: dict[str, Any] | None = None
    if a.ask_payment:
        if person is None:
            raise ToolProblem("invalid", "A payment reminder is for one person. Say who it is for.")
        pending = await sc.conn.fetchval(
            "select coalesce(sum(balance_inr), 0) from order_balances where customer_entity_id = $1 and balance_inr > 0",
            person["id"]) or Decimal(0)
        if pending <= 0:
            raise ToolProblem("invalid", f"{person['name']} owes nothing, so there is no payment to ask for. Tell the owner.")
        unknown.discard(number_key(pending))
        own_id = await upi_id(sc)
        lines = [f"Balance: {inr(pending)}"]
        payment = {"amount_inr": pending, "upi_id": own_id}
        if own_id:
            lines.append(f"UPI: {own_id}")
            request = {"k": "pay", "pa": own_id, "pn": business_name(sc), "am": number_key(pending), "to": person["name"],
                       "l": (sc.seller.get("primary_language") or "en")[:2]}
            path = "/pay/" + sign(request, sc.app.settings.share_secret)
            payment["page"] = path
            lines.append((sc.app.settings.public_url + path) if sc.app.settings.public_url
                         else upi_link(own_id, business_name(sc), pending))
        else:
            notes.append("No UPI id is saved, so the message has the amount but no way to pay. Ask the owner for "
                         "their UPI id once and save it with remember_fact (subject business, predicate upi_id).")
        text += "\n\n" + "\n".join(lines)

    stated = ", ".join(inr(x) for x in sorted(unknown, key=float))
    if unknown and person is not None:
        # A message to one customer about money is a statement of their account. It may only
        # carry figures from the records.
        raise ToolProblem(
            "invalid", f"The message states {stated}, which is not in the owner's records or words. For what "
            f"{person['name']} owes, set ask_payment and leave the amount out of your text. For anything else, "
            "look the figure up first or ask the owner.")
    if unknown:
        notes.append(f"{stated} in this message is the assistant's suggestion, not a figure from the records. "
                     "Tell the owner to check it before sending.")
    share = {
        "kind": "message", "to": person["name"] if person else None, "phone": phone, "text": text,
        "link": whatsapp_link(phone, text), "payment": jsonable(payment),
        "check": [inr(x) for x in sorted(unknown, key=float)] or None,
    }
    says = f"A message for {person['name']} is ready to send." if person else "The message is ready to send."
    return {"status": "ok", "share": share, "says": says, **({"notes": notes} if notes else {})}


BUSINESS_FACTS = ("gstin", "legal_name", "address", "state", "gst_rate", "invoice_prefix", "fssai")
SNAPSHOT_KEYS = ("order_no", "invoice_no", "prefix", "fy", "date", "customer", "customer_gstin", "customer_phone",
                 "place_of_supply", "interstate", "lines", "discount", "delivery", "total", "tax", "title", "seller")


async def facts_of(sc: SellerCtx, entity_id: Any, predicates: tuple[str, ...]) -> dict[str, Any]:
    """The current value of a few facts about one node, by predicate."""
    rows = await sc.conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate = any($2::text[]) order by valid_from", entity_id, list(predicates))
    return {r["predicate"]: r["object_value"] for r in rows}


async def invoice_number(sc: SellerCtx, order_id: Any) -> dict[str, Any]:
    """The order's invoice number: given once, the next in this financial year, and kept for ever."""
    c = sc.conn
    row = await c.fetchrow("select fy, number, issued_at from invoices where order_id = $1", order_id)
    if row is None:
        fy = financial_year(sc.now.date())
        await c.execute("select pg_advisory_xact_lock(hashtext($1))", f"invoice:{sc.seller_id}")
        number = int(await c.fetchval("select coalesce(max(number), 0) from invoices where fy = $1", fy)) + 1
        row = await c.fetchrow(
            "insert into invoices (seller_id, order_id, fy, number) values ($1, $2, $3, $4) returning fy, number, issued_at",
            sc.seller_id, order_id, fy, number)
    return dict(row)


def _share(amount: Decimal, part: Decimal, whole: Decimal) -> Decimal:
    return (amount * part / whole).quantize(Decimal("0.01")) if whole else Decimal("0.00")


async def bill_of(sc: SellerCtx, order_id: Any, interstate: bool = False) -> dict[str, Any]:
    """One order as a numbered invoice. Every figure is read from the saved order and the payments
    against it. With the business's GSTIN on record it is a tax invoice: the GST inside each price is
    shown, split CGST and SGST in the state or IGST across states; without one, a plain invoice."""
    c = sc.conn
    o = await c.fetchrow(
        "select o.id, o.order_no, o.placed_at, o.discount_inr, o.delivery_inr, o.total_inr, o.customer_entity_id,"
        " cu.name as customer, cu.phone as customer_phone,"
        " coalesce(b.paid_inr, 0) as paid, coalesce(b.balance_inr, o.total_inr) as balance"
        " from orders o left join entities cu on cu.id = o.customer_entity_id"
        " left join order_balances b on b.order_id = o.id where o.id = $1", order_id)
    if o is None:
        raise ToolProblem("not_found", "There is no such order.")
    rows = await c.fetch(
        "select ol.description, ol.qty, ol.unit, ol.unit_price_inr, ol.line_total_inr,"
        " coalesce(i.attributes, '{}'::jsonb) as attributes from order_lines ol"
        " left join items i on i.id = ol.item_id where ol.order_id = $1 order by ol.id", order_id)
    about = await facts_of(sc, sc.business_entity_id, BUSINESS_FACTS)
    gstin = valid_gstin(about.get("gstin"))
    customer_facts = await facts_of(sc, o["customer_entity_id"], ("gstin", "address")) if o["customer_entity_id"] else {}
    customer_gstin = valid_gstin(customer_facts.get("gstin"))
    stamp = await invoice_number(sc, o["id"])
    prefix = str(about.get("invoice_prefix") or "INV")
    seller_state = str(about.get("state") or state_of(gstin) or "").strip() or None
    customer_state = state_of(customer_gstin)
    if customer_gstin and seller_state and customer_state and customer_state != seller_state:
        interstate = True
    lines = [{"qty": f"{qty_str(r['qty'])} {r['unit']}", "name": r["description"], "unit_price": r["unit_price_inr"],
              "total": r["line_total_inr"], "hsn": (r["attributes"] or {}).get("hsn"),
              "rate": rate_of((r["attributes"] or {}).get("gst_rate"))} for r in rows]
    bill: dict[str, Any] = {
        "business": business_name(sc), "order_id": str(o["id"]), "order_no": o["order_no"],
        "date": f"{o['placed_at'].astimezone(sc.now.tzinfo):%d %b %Y}", "customer": o["customer"],
        "customer_id": str(o["customer_entity_id"]) if o["customer_entity_id"] else None,
        "customer_phone": o["customer_phone"], "customer_gstin": customer_gstin,
        "customer_address": customer_facts.get("address"),
        "lines": lines, "discount": o["discount_inr"], "delivery": o["delivery_inr"], "total": o["total_inr"],
        "paid": o["paid"], "balance": o["balance"], "upi_id": await upi_id(sc),
        "invoice_no": invoice_label(prefix, stamp["fy"], stamp["number"]), "prefix": prefix, "fy": stamp["fy"],
        "issued": f"{stamp['issued_at'].astimezone(sc.now.tzinfo):%d %b %Y}",
        "title": "Tax Invoice" if gstin else "Invoice",
        "seller": {"name": str(about.get("legal_name") or business_name(sc)), "gstin": gstin,
                   "address": about.get("address"), "state": seller_state, "fssai": valid_fssai(about.get("fssai"))},
        "language": (sc.seller.get("primary_language") or "en")[:2],
        "date_iso": o["placed_at"].astimezone(sc.now.tzinfo).date().isoformat(),
        "interstate": bool(interstate), "place_of_supply": customer_state or seller_state, "tax": None,
    }
    if gstin:
        default_rate = rate_of(about.get("gst_rate"))
        subtotal = sum((Decimal(str(r["line_total_inr"])) for r in rows), Decimal(0))
        discount = Decimal(str(o["discount_inr"] or 0))
        given = Decimal("0.00")
        taxed: list[dict[str, Any]] = []
        totals = {"taxable": Decimal("0.00"), "cgst": Decimal("0.00"), "sgst": Decimal("0.00"), "igst": Decimal("0.00"),
                  "tax": Decimal("0.00")}
        missing: list[str] = []
        for n, line in enumerate(lines):
            amount = Decimal(str(line["total"]))
            cut = discount - given if n == len(lines) - 1 else _share(discount, amount, subtotal)
            given += cut
            net = amount - cut
            rate = line["rate"] if line["rate"] is not None else default_rate
            if rate is None:
                missing.append(line["name"])
                part = {"taxable": net, "cgst": Decimal("0.00"), "sgst": Decimal("0.00"), "igst": Decimal("0.00"),
                        "tax": Decimal("0.00"), "rate": None}
            else:
                part = inside(net, rate, interstate)
            taxed.append({"name": line["name"], "hsn": line["hsn"], "qty": line["qty"], "amount": net, **part})
            for k in totals:
                totals[k] += part[k]
        delivery = Decimal(str(o["delivery_inr"] or 0))
        if delivery:
            rates = [x["rate"] for x in taxed if x["rate"] is not None]
            rate = default_rate if default_rate is not None else (max(rates) if rates else None)
            part = (inside(delivery, rate, interstate) if rate is not None else
                    {"taxable": delivery, "cgst": Decimal("0.00"), "sgst": Decimal("0.00"), "igst": Decimal("0.00"),
                     "tax": Decimal("0.00"), "rate": None})
            taxed.append({"name": "Delivery", "hsn": None, "qty": "", "amount": delivery, **part})
            for k in totals:
                totals[k] += part[k]
        totals["taxable"] = Decimal(str(o["total_inr"])) - totals["tax"]     # the customer's total is exact; the split rounds
        bill["tax"] = {"lines": taxed, "totals": totals, "missing_rates": missing, "inclusive": True}
    await c.execute("update invoices set snapshot = $2 where order_id = $1", o["id"],
                    jsonable({k: bill[k] for k in SNAPSHOT_KEYS}))
    return bill


class BillArgs(BaseModel):
    order: str | None = Field(None, description="The order number, such as 12 or #12.")
    customer: str | None = Field(None, description="Or the customer, when they have one order it could be.")
    interstate: bool = Field(False, description="True when the customer is in another state, so the GST is IGST "
                                                "instead of CGST and SGST. A customer GSTIN on record decides this by itself.")


@tool(
    "make_bill", model=BillArgs, kind="read",
    description="""Make the numbered invoice for one order from the records, as a page, a picture and text
    the owner can forward to the customer. With the business's GSTIN saved it is a tax invoice showing the GST
    inside each price. Every figure comes from the saved order and the payments against it, so do not work
    any of them out yourself. Use it when the owner asks for a bill, an invoice or a receipt.""",
)
async def make_bill(sc: SellerCtx, a: BillArgs) -> dict[str, Any]:
    customer = None
    if a.customer and not a.order:
        customer, _ = await pick_entity(sc, a.customer, exclude=(*NOT_A_PARTY, "business"), what="customer",
                                        prefer_pending=True)
    order = await pick_order(sc, a.order, customer_id=customer["id"] if customer else None, open_only=False)
    bill = await bill_of(sc, order["id"], interstate=a.interstate)
    if bill["customer_id"]:
        sc.touch(bill["customer_id"])
    settings = sc.app.settings
    token = sign({"k": "bill", "s": str(sc.seller_id), "o": bill["order_id"]}, settings.share_secret)
    text = bill_text(bill)
    phone = await phone_of(sc, bill["customer_id"]) if bill["customer_id"] else None
    page = f"{settings.public_url}/bill/{token}" if settings.public_url else None
    share = {
        "kind": "bill", "to": bill["customer"], "phone": phone, "text": text, "order": f"#{bill['order_no']}",
        "invoice": bill["invoice_no"], "title": bill["title"],
        "link": whatsapp_link(phone, text + (f"\n{page}" if page else "")),
        "image": f"/bill/{token}.svg", "page": page or f"/bill/{token}",
    }
    says = (f"{bill['title']} {bill['invoice_no']} for order #{bill['order_no']}"
            + (f" ({bill['customer']})" if bill["customer"] else "")
            + f": total {inr(bill['total'])}, paid {inr(bill['paid'])}, balance {inr(bill['balance'])}.")
    notes: list[str] = []
    if bill["tax"]:
        t = bill["tax"]["totals"]
        says += (f" GST inside the price {inr(t['tax'])}"
                 + (f" (IGST)." if bill["interstate"] else f" (CGST {inr(t['cgst'])} + SGST {inr(t['sgst'])})."))
        if bill["tax"]["missing_rates"]:
            notes.append("No GST rate is saved for " + ", ".join(bill["tax"]["missing_rates"]) +
                         ", so no tax is shown on those lines. Ask the owner the rate once and save it with set_item "
                         "(gst_rate), or a usual rate for the business with remember_fact (gst_rate).")
    out = {"status": "ok", "share": share, "says": says, "bill": jsonable(
        {k: bill[k] for k in ("order_no", "invoice_no", "title", "customer", "total", "paid", "balance", "tax")})}
    if notes:
        out["notes"] = notes
    return out


class BillDataArgs(BaseModel):
    order_id: str


@tool("bill_data", model=BillDataArgs, scope="ops", kind="read", log=False,
      description="Channel use: the bill for one order, for the page a customer opens from a signed link.")
async def bill_data(sc: SellerCtx, a: BillDataArgs) -> dict[str, Any]:
    interstate = bool(await sc.conn.fetchval(
        "select (snapshot->>'interstate')::boolean from invoices where order_id::text = $1", a.order_id))
    return {"status": "ok", "bill": jsonable(await bill_of(sc, a.order_id, interstate=interstate))}
