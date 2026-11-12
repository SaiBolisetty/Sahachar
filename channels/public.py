"""Pages someone opens from a link the owner forwarded: a shared list, a bill, a payment page,
a product's picture.

Whoever opens them has no account, so the link itself is the permission. It carries a token
this server signed; a token that was made up, altered or has expired opens nothing, and a
shared list also stops the moment the owner says so. The pages hold no script.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from html import escape
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

logger = logging.getLogger(__name__)

from mcp_server.config import Settings
from mcp_server.sharing import bill_svg, unsign, upi_link
from mcp_server.util import inr

from .page_words import LANGS, WORDS, lang_of, w
from .storefront import (DEFAULT_TITLES, SCRIPT_HASH, STYLE as SHOP_STYLE, invoice_html as shop_invoice_html, order_html, pay_html,
                         storefront_html)
from fastapi.responses import RedirectResponse

FONTS = ("https://fonts.googleapis.com/css2?family=Baloo+2:wght@600;700;800&family=Baloo+Tammudu+2:wght@600;700"
         "&family=Hind:wght@400;500;600&family=Hind+Guntur:wght@400;500;600&display=swap")
SAFE = {
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src https://fonts.gstatic.com; img-src 'self' data:; form-action 'self'"),
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
    "Cache-Control": "private, max-age=60",
}
# The same look as the app: a clean white page, haldi for the one action, kumkum for what is
# owed, a neelam band with the business's name, Baloo for headings and Hind for reading.
STYLE = """
:root{--ink:#1A1611;--ink2:#564E45;--ink3:#72695D;--line:#ECE6DA;--soft:#F6F3EC;--haldi:#FFC21A;--haldi-soft:#FFF1C4;
--kumkum:#C3261B;--neelam:#1D3A8A;--patta:#16794A;--disp:'Baloo 2','Baloo Tammudu 2',system-ui,sans-serif;
--body:'Hind','Hind Guntur','Nirmala UI',system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--soft);color:var(--ink);font-family:var(--body);font-size:16px;line-height:1.5}
main{max-width:720px;margin:0 auto;padding:20px 14px 40px}
.sheet{background:#fff;border-radius:22px;overflow:hidden;box-shadow:0 24px 60px -30px rgba(50,35,15,.35)}
.band{background:var(--neelam);color:#fff;padding:22px 24px 20px}
.band .biz{font-family:var(--disp);font-weight:700;font-size:15px;opacity:.85;letter-spacing:.01em}
.band h1{font-family:var(--disp);font-weight:700;font-size:30px;line-height:1.15;margin:2px 0 0}
.band .sub{font-size:15px;opacity:.85;margin-top:2px}
.bar{display:block;width:56px;height:5px;border-radius:3px;background:var(--haldi);margin-top:14px}
.body{padding:8px 24px 22px}
.note{margin:16px 0 4px;padding:10px 14px;border-radius:12px;background:var(--haldi-soft);font-size:15px}
h2{font-family:var(--disp);font-weight:700;font-size:16px;color:var(--kumkum);margin:22px 0 2px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{font-size:12.5px;font-weight:600;color:var(--ink3);text-align:left;padding:12px 8px 8px 0;border-bottom:1px solid var(--line)}
td{padding:13px 8px 13px 0;border-bottom:1px solid var(--line);vertical-align:middle}
tr:last-child td{border-bottom:0}
th.r,td.r{text-align:right;padding-right:0;white-space:nowrap}
td.lead{font-weight:600}
.one td{font-size:17px;padding:14px 0}
.order{display:inline-block;margin-left:10px;padding:5px 13px;border-radius:999px;background:var(--haldi);color:var(--ink);
font-family:var(--disp);font-weight:700;font-size:13.5px;text-decoration:none;white-space:nowrap}
.sums{margin-top:18px;padding:6px 16px;border-radius:14px;background:var(--soft)}
.sums div{display:flex;justify-content:space-between;gap:16px;padding:9px 0;border-bottom:1px solid var(--line)}
.sums div:last-child{border-bottom:0;font-family:var(--disp);font-weight:700;font-size:20px}
.foot{margin-top:16px;text-align:center;font-size:12.5px;color:var(--ink3)}
.pay{display:block;text-align:center;background:var(--haldi);color:var(--ink);text-decoration:none;font-family:var(--disp);
font-weight:700;font-size:19px;padding:15px;border-radius:12px;margin-top:8px}
.amount{font-family:var(--disp);font-weight:800;font-size:52px;line-height:1;margin:18px 0 14px;text-align:center}
.center{text-align:center}.upi{font-family:var(--disp);font-weight:700;font-size:20px;user-select:all}
.gone{padding:40px 24px;text-align:center}.gone h1{font-family:var(--disp);font-size:24px;margin:0 0 6px}
.catalogue{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:14px;margin-top:14px}
.item{display:flex;flex-direction:column;gap:6px}
.pic{aspect-ratio:1;border-radius:14px;overflow:hidden;background:var(--soft)}
.pic img{width:100%;height:100%;object-fit:cover;display:block}
.nopic{width:100%;height:100%;display:grid;place-items:center;font-family:var(--disp);font-weight:700;font-size:40px;color:var(--ink3)}
.item .name{font-weight:600;line-height:1.3;margin-top:2px}
.item .cost{display:flex;align-items:center;justify-content:space-between;gap:8px;font-variant-numeric:tabular-nums}
.item .order{margin-left:0}
svg{display:block;width:100%;height:auto}
.qty{width:72px;padding:8px 6px;border:1.5px solid var(--line);border-radius:10px;font:inherit;font-size:16px;text-align:center;
background:#fff;color:var(--ink);margin-left:8px}
.qty:focus{outline:none;border-color:var(--neelam)}
.orderbox{margin-top:22px;padding:18px 18px 20px;border-radius:16px;background:var(--soft)}
.orderbox h2{margin:0 0 4px;color:var(--ink)}
.orderbox label{display:block;margin-top:12px;font-size:13.5px;color:var(--ink2);font-weight:600}
.orderbox input,.orderbox textarea{display:block;width:100%;margin-top:4px;padding:11px 12px;border:1.5px solid var(--line);
border-radius:12px;font:inherit;font-size:16px;background:#fff;color:var(--ink)}
.orderbox input:focus,.orderbox textarea:focus{outline:none;border-color:var(--neelam)}
.send{display:block;width:100%;margin-top:16px;padding:14px;border:0;border-radius:12px;background:var(--haldi);color:var(--ink);
font-family:var(--disp);font-weight:700;font-size:18px;cursor:pointer}
.hint{font-size:13.5px;color:var(--ink3);margin:8px 0 0}.hint a{color:var(--neelam)}
.err{margin:10px 0 0;padding:10px 12px;border-radius:10px;background:#FBE4E1;color:var(--kumkum);font-weight:600}
.ok{font-size:17px;margin:14px 0 10px}
.hp{position:absolute;left:-9999px;width:1px;height:1px;opacity:0}
.parties{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:16px 0 6px;font-size:14px}
.parties .k{font-size:12px;color:var(--ink3);text-transform:uppercase;letter-spacing:.04em}
.parties .v{font-weight:600}.parties div div{line-height:1.4}
.small{font-size:13px;color:var(--ink3)}
@media print{body{background:#fff}main{max-width:none;padding:0}.sheet{box-shadow:none;border-radius:0}.foot,.pay{display:none}
 .band{background:#fff;color:var(--ink);padding:0 0 12px;border-bottom:3px solid var(--haldi)}.bar{display:none}}
@media (max-width:560px){
 .parties{grid-template-columns:1fr}
 .band{padding:18px 18px 16px}.band h1{font-size:25px}.body{padding:4px 18px 18px}
 .wide thead{display:none}.wide tr{display:block;padding:12px 0;border-bottom:1px solid var(--line)}
 .wide tr:last-child{border-bottom:0}.wide td{display:flex;justify-content:space-between;gap:14px;padding:3px 0;border:0;text-align:right}
 .wide td::before{content:attr(data-label);color:var(--ink3);font-size:13px;text-align:left;font-weight:400}
 .wide td:empty{display:none}
}
"""


def page(title: str, body: str, status: int = 200, headers: dict[str, str] | None = None, lang: str = "en") -> HTMLResponse:
    return HTMLResponse(
        f'<!doctype html><html lang="{lang_of(lang)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f'<title>{escape(title)}</title><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
        f'<link rel="stylesheet" href="{FONTS}"><style>{STYLE}{SHOP_STYLE}</style></head><body><main>{body}</main></body></html>',
        status_code=status, headers={**SAFE, **(headers or {})})


# The shop page runs one fixed script (the cart and the checkout sheet); its hash is the only one allowed.
SHOP_HEADERS = {"Content-Security-Policy": SAFE["Content-Security-Policy"] + f"; script-src {SCRIPT_HASH}"}


YEAR = 365 * 24 * 3600


def page_lang(request: Request, fallback: Any = None, form_value: Any = None) -> str:
    """The language a customer reads in: the link's ?l=, a form's l, the phone's saved choice, the owner's."""
    for value in (request.query_params.get("l"), form_value, request.cookies.get("l")):
        if value in LANGS:
            return str(value)
    return lang_of(fallback)


def keep_lang(response: Response, request: Request, chosen: str | None = None) -> Response:
    """A language picked on any page is kept on the phone for the shop's other pages."""
    asked = chosen or request.query_params.get("l")
    if asked in LANGS and request.cookies.get("l") != asked:
        response.set_cookie("l", str(asked), max_age=YEAR, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https")
    return response


def refusal(result: dict[str, Any], lang: str) -> str:
    """Why the core said no, in the customer's language when it gave a code; its own words otherwise."""
    code = result.get("code")
    if code and f"no.{code}" in WORDS["en"]:
        return w(lang, f"no.{code}", name=result.get("name") or "", most=result.get("most") or "", unit=result.get("unit") or "")
    return (result.get("problems") or [w(lang, "no.failed")])[0]


def last_cookie(view_id: str) -> str:
    return "o" + view_id.replace("-", "")[:16]


def read_last(request: Request, view_id: str) -> dict[str, Any] | None:
    """What this phone ordered from this shop page last time, if it kept it."""
    raw = request.cookies.get(last_cookie(view_id))
    if not raw:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
        return None
    lines = [(str(x[0])[:64], x[1]) for x in data["lines"][:20] if isinstance(x, list) and len(x) == 2]
    return {"lines": lines, **{k: str(data.get(k) or "")[:240] for k in ("name", "phone", "fulfilment", "address")}}


def keep_last(response: Response, request: Request, view_id: str, lines: list[dict[str, Any]], values: dict[str, str]) -> None:
    """Keep this order on the customer's own phone, only for this shop's pages: the next one is one tap."""
    data = {"lines": [[x["item"], x["qty"]] for x in lines], "name": values.get("name", "")[:80],
            "phone": values.get("phone", "")[:20], "fulfilment": values.get("fulfilment", ""),
            "address": values.get("address", "")[:240]}
    raw = base64.urlsafe_b64encode(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).decode().rstrip("=")
    response.set_cookie(last_cookie(view_id), raw, max_age=180 * 24 * 3600, httponly=True, samesite="lax",
                        path="/v/", secure=request.url.scheme == "https")


def is_shop(view: dict[str, Any]) -> bool:
    return any(s.get("items") for s in view.get("sections") or [])


def band(business: str, title: str, sub: str | None = None) -> str:
    return (f'<div class="band"><div class="biz">{escape(business)}</div><h1>{escape(title)}</h1>'
            + (f'<div class="sub">{escape(sub)}</div>' if sub else "") + '<span class="bar"></span></div>')


def _ask(order_phone: str | None, name: str) -> str:
    """The per-row way to order when the page itself takes no orders: a WhatsApp link to the shop."""
    if not order_phone:
        return ""
    link = f"https://wa.me/{order_phone}?text={quote('I would like to order: ' + name, safe='')}"
    return f'<a class="order" href="{escape(link, quote=True)}" rel="noopener">Order</a>'


def _qty(item: dict[str, Any] | None) -> str:
    """A quantity box for one product, named by the product's id so the server prices it from the records."""
    if not item:
        return ""
    return (f'<input class="qty" type="number" name="q:{escape(item["id"], quote=True)}" min="0" max="999" step="any" '
            f'inputmode="decimal" placeholder="0" aria-label="Quantity of {escape(item["name"], quote=True)} ({escape(item["unit"])})">')


def table(section: dict[str, Any], order_phone: str | None, business: str, orderable: bool = False) -> str:
    """One section of a view as a table. On a phone a wide table turns into a stack of labelled rows."""
    columns, align = section.get("columns") or [], section.get("align") or ""
    items = section.get("items") if orderable else None
    out = [f"<h2>{escape(section['heading'])}</h2>" if section.get("heading") else ""]
    out.append(f'<table class="{"wide" if len(columns) > 3 else "one" if len(columns) <= 1 else ""}">')
    if columns:
        out.append("<thead><tr>" + "".join(
            f'<th class="{"r" if align[i:i + 1] == "r" else ""}">{escape(c)}</th>' for i, c in enumerate(columns))
            + ('<th class="r">Qty</th>' if items else "") + "</tr></thead>")
    out.append("<tbody>")
    for n, row in enumerate(section["rows"]):
        cells = []
        for i, cell in enumerate(row):
            extra = _ask(order_phone, str(row[0])) if not items and i == len(row) - 1 else ""
            label = f' data-label="{escape(columns[i], quote=True)}"' if i < len(columns) else ""
            kind = "r" if align[i:i + 1] == "r" else ("lead" if i == 0 else "")
            cells.append(f'<td class="{kind}"{label}>{escape(str(cell))}{extra}</td>')
        if items:
            cells.append(f'<td class="r" data-label="Qty">{_qty(items[n] if n < len(items) else None)}</td>')
        out.append("<tr>" + "".join(cells) + "</tr>")
    return "".join(out) + "</tbody></table>"


def catalogue(section: dict[str, Any], order_phone: str | None, orderable: bool = False) -> str:
    """A price list with pictures: one card per item, the photo above the name and the price."""
    items = section.get("items") if orderable else None
    out = [f"<h2>{escape(section['heading'])}</h2>" if section.get("heading") else "", '<div class="catalogue">']
    for n, (row, picture) in enumerate(zip(section["rows"], section.get("images") or [])):
        name, rest = str(row[0]), [str(cell) for cell in row[1:] if cell]
        shown = (f'<img src="{escape(picture, quote=True)}" alt="" loading="lazy">' if picture
                 else f'<div class="nopic">{escape(name[:1].upper())}</div>')
        ask = _qty(items[n] if n < len(items) else None) if items else _ask(order_phone, name)
        out.append(f'<div class="item"><div class="pic">{shown}</div><div class="name">{escape(name)}</div>'
                   f'<div class="cost"><span>{escape(" · ".join(rest))}</span>{ask}</div></div>')
    return "".join(out) + "</div>"


def order_form(view: dict[str, Any], error: str | None = None, values: dict[str, str] | None = None) -> str:
    """Who is ordering. The quantities are in the rows above; this is the name, the number and a note."""
    v = values or {}
    shop = view.get("order_phone")
    out = ['<div class="orderbox" id="order"><h2>Order from this list</h2>']
    if error:
        out.append(f'<div class="err">{escape(error)}</div>')
    out.append('<p class="hint">Fill in the quantities above, then your details. Nothing is paid here: '
               f'{escape(view["business"])} confirms the order with you.</p>')
    out.append(f'<label>Your name<input name="name" maxlength="80" required autocomplete="name" '
               f'value="{escape(v.get("name", ""), quote=True)}"></label>')
    out.append(f'<label>Mobile number<input name="phone" type="tel" inputmode="numeric" maxlength="20" required '
               f'autocomplete="tel" value="{escape(v.get("phone", ""), quote=True)}"></label>')
    out.append(f'<label>Anything to add (optional)<textarea name="note" maxlength="200" rows="2">{escape(v.get("note", ""))}</textarea></label>')
    out.append('<input type="text" name="website" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">')
    out.append('<button class="send" type="submit">Send order</button>')
    if shop:
        link = f"https://wa.me/{shop}?text={quote('I would like to order from your list', safe='')}"
        out.append(f'<p class="hint">Or <a href="{escape(link, quote=True)}" rel="noopener">message {escape(view["business"])} on WhatsApp</a>.</p>')
    return "".join(out) + "</div>"


def view_html(view: dict[str, Any], token: str | None = None, error: str | None = None,
              values: dict[str, str] | None = None) -> str:
    orderable = bool(token and view.get("accept_orders") and any(s.get("items") for s in view["sections"]))
    body = [band(view["business"], view["title"], view.get("subtitle")), '<div class="body">']
    if view.get("note"):
        body.append(f'<div class="note">{escape(view["note"])}</div>')
    if orderable:
        body.append(f'<form method="post" action="/v/{escape(token, quote=True)}/order" class="orderform">')
    body += [catalogue(section, view.get("order_phone"), orderable) if section.get("images")
             else table(section, view.get("order_phone"), view["business"], orderable)
             for section in view["sections"] if section["rows"]]
    if view.get("summary"):
        body.append('<div class="sums">' + "".join(
            f"<div><span>{escape(label)}</span><span>{escape(value)}</span></div>" for label, value in view["summary"]) + "</div>")
    if orderable:
        body.append(order_form(view, error, values) + "</form>")
    body.append("</div>")
    return (f'<div class="sheet">{"".join(body)}</div>'
            f'<p class="foot">As of {escape(view["updated"])}. Shared by {escape(view["business"])} with Sahachar.</p>')


def sent_html(r: dict[str, Any]) -> str:
    """What the customer sees once the order is with the shop."""
    rows = "".join(f'<tr><td class="lead">{escape(x["name"])}</td><td>{escape(x["qty"])}</td>'
                   f'<td class="r">{escape(inr(x["total_inr"]))}</td></tr>' for x in r["lines"])
    shop = (f'<p class="hint">Questions? <a href="https://wa.me/{escape(r["shop_phone"], quote=True)}" rel="noopener">'
            f'Message {escape(r["business"])} on WhatsApp</a>.</p>') if r.get("shop_phone") else ""
    return (f'<div class="sheet">{band(r["business"], "Order sent")}<div class="body">'
            f'<p class="ok">Thank you, {escape(r["customer"])}. {escape(r["business"])} has your order and will '
            f'confirm it with you on {escape(r["phone"])}.</p>'
            f'<table><tbody>{rows}</tbody></table>'
            f'<div class="sums"><div><span>Total</span><span>{escape(inr(r["total_inr"]))}</span></div></div>'
            + (f'<p class="small">Your note: {escape(r["note"])}</p>' if r.get("note") else "")
            + shop + "</div></div>"
            '<p class="foot">Nothing is charged on this page. The shop confirms the order and arranges payment with you.</p>')


def invoice_html(b: dict[str, Any]) -> str:
    """A numbered invoice, a tax invoice when the business has a GSTIN. Prints on A4 from the browser."""
    tax = b.get("tax")
    seller = b.get("seller") or {}
    no = b.get("invoice_no") or f"#{b['order_no']}"
    head = band(b["business"], b.get("title") or "Bill", f"{no} · {b['date']}")

    def block(label: str, lines: list[str | None]) -> str:
        shown = "".join(f"<div>{escape(x)}</div>" for x in lines if x)
        return f'<div><div class="k">{escape(label)}</div>{shown}</div>'

    parties = '<div class="parties">' + block("From", [
        seller.get("name") or b["business"], f"GSTIN {seller['gstin']}" if seller.get("gstin") else None,
        seller.get("address"), seller.get("state")]) + block("Bill to", [
        b.get("customer") or "Customer", b.get("customer_phone"),
        f"GSTIN {b['customer_gstin']}" if b.get("customer_gstin") else None, b.get("customer_address")]) + "</div>"
    if tax:
        inter = b.get("interstate")
        cols = ["Item", "HSN", "Qty", "Taxable", "GST", "IGST" if inter else "CGST", None if inter else "SGST", "Total"]
        cols = [c for c in cols if c]
        rows = []
        for x in tax["lines"]:
            amount = float(x["amount"])
            cells = [x["name"], x.get("hsn") or "", x.get("qty") or "", inr(x["taxable"]),
                     (f"{float(x['rate']):g}%" if x.get("rate") is not None else "")]
            cells += [inr(x["igst"])] if inter else [inr(x["cgst"]), inr(x["sgst"])]
            cells.append(inr(amount))
            rows.append(cells)
        t = tax["totals"]
        sums = [("Taxable value", inr(t["taxable"]))]
        sums += [("IGST", inr(t["igst"]))] if inter else [("CGST", inr(t["cgst"])), ("SGST", inr(t["sgst"]))]
    else:
        cols = ["Item", "Qty", "Rate", "Amount"]
        rows = [[x["name"], x["qty"], inr(x["unit_price"]), inr(x["total"])] for x in b["lines"]]
        sums = []
        if float(b["discount"]):
            sums.append(("Discount", "−" + inr(b["discount"])))
        if float(b["delivery"]):
            sums.append(("Delivery", inr(b["delivery"])))
    sums.append(("Total", inr(b["total"])))
    if float(b["paid"]):
        sums.append(("Paid", inr(b["paid"])))
    sums.append(("Balance", inr(b["balance"])) if float(b["balance"]) > 0 else ("Fully paid", "Thank you!"))
    table_html = ('<table class="wide"><thead><tr>' + "".join(
        f'<th class="{"r" if i else ""}">{escape(c)}</th>' for i, c in enumerate(cols)) + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join(
            f'<td class="{"lead" if i == 0 else "r"}" data-label="{escape(cols[i], quote=True)}">{escape(str(c))}</td>'
            for i, c in enumerate(row)) + "</tr>" for row in rows) + "</tbody></table>")
    sums_html = '<div class="sums">' + "".join(f"<div><span>{escape(k)}</span><span>{escape(v)}</span></div>" for k, v in sums) + "</div>"
    notes = []
    if tax:
        notes.append("Prices include GST." + (" Place of supply: " + escape(b["place_of_supply"]) if b.get("place_of_supply") else ""))
        if tax.get("missing_rates"):
            notes.append("No GST rate is on record for: " + escape(", ".join(tax["missing_rates"])) + ".")
    if float(b["discount"]) and tax:
        notes.append(f"After a discount of {escape(inr(b['discount']))}.")
    notes.append(f"Order #{b['order_no']}" + (f", placed {escape(b['date'])}" if b.get("date") else "") + ".")
    pay = ""
    if b.get("upi_id") and float(b["balance"]) > 0:
        pay = (f'<a class="pay" href="{escape(upi_link(b["upi_id"], b["business"], b["balance"]), quote=True)}">'
               f'Pay {escape(inr(b["balance"]))} by UPI</a><p class="center small" style="margin:6px 0 0">UPI id {escape(b["upi_id"])}</p>')
    return (f'<div class="sheet">{head}<div class="body">{parties}{table_html}{sums_html}'
            f'<p class="small" style="margin-top:12px">{" ".join(notes)}</p>{pay}</div></div>'
            f'<p class="foot">{escape(b.get("title") or "Bill")} from {escape(b["business"])}, made with Sahachar.</p>')


# Anyone can open a shared page, so a form on it is guarded the plain way: so many sends an hour
# from one address or for one list, a hidden field no person fills in, and the core's own limits.
_HITS: dict[str, deque] = {}
MOST_SENDS = {"ip": 40, "view": 120}


def allowed(key: str, limit: int, window: int = 3600) -> bool:
    now = time.monotonic()
    hits = _HITS.setdefault(key, deque())
    while hits and now - hits[0] > window:
        hits.popleft()
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


def add_public_pages(app: FastAPI, settings: Settings, brain: Callable[[], Any],
                     notify: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None) -> None:
    """`notify(seller_id, {"text": ...})`, when given, tells the owner at once about an order placed
    on their page, by whatever reaches them when the app is closed."""
    gone = HTTPException(404, "This link is not valid, or it has expired. Ask the shop for a new one.")

    def no_longer(lang: str = "en") -> HTMLResponse:
        return page(w(lang, "gone.title"), f'<div class="sheet"><div class="gone"><h1>{escape(w(lang, "gone.title"))}</h1>'
                    f"<p>{escape(w(lang, 'gone.text'))}</p></div></div>", 410, lang=lang)

    @app.get("/v/{token}", include_in_schema=False)
    async def shared_view(token: str, request: Request) -> HTMLResponse:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "view":
            return no_longer(page_lang(request))
        found = await brain().call("view_data", {"view_id": str(claim.get("v"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            return no_longer(page_lang(request))
        view = found["view"]
        if is_shop(view):
            lang = page_lang(request, (view.get("shop") or {}).get("language"))
            last = read_last(request, str(claim.get("v")))
            again = bool(last) and request.query_params.get("again") == "1"
            qtys = {item: f"{float(qty):g}" for item, qty in (last or {}).get("lines", [])} if again else None
            values = {k: last.get(k, "") for k in ("name", "phone", "fulfilment", "address")} if last else None
            title = w(lang, "price_list") if (view.get("title") or "").strip().lower() in DEFAULT_TITLES else view["title"]
            shown = page(f"{view['business']} · {title}",
                         storefront_html(view, token, values=values, qtys=qtys, lang=lang, last=last, opened=again),
                         headers={**SHOP_HEADERS, "Cache-Control": "private, no-store"}, lang=lang)
            return keep_lang(shown, request)
        return page(f"{view['title']} · {view['business']}", view_html(view, token))

    @app.post("/v/{token}/order", include_in_schema=False)
    async def place_order(token: str, request: Request) -> HTMLResponse:
        """A customer's order from a shared price list. Nothing is saved: the core holds it as a
        question for the owner, who confirms it in the app or in the conversation."""
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "view":
            return no_longer()
        seller_id, view_id = str(claim.get("s")), str(claim.get("v"))
        form = await request.form()
        lang = page_lang(request, None, form.get("l"))
        ip = request.client.host if request.client else "?"
        if not allowed(f"ip:{ip}", MOST_SENDS["ip"]) or not allowed(f"view:{view_id}", MOST_SENDS["view"]):
            return page(w(lang, "e.busy_title"), f'<div class="sheet"><div class="gone"><h1>{escape(w(lang, "e.busy_title"))}</h1>'
                        f"<p>{escape(w(lang, 'e.busy'))}</p></div></div>", 429, lang=lang)
        values = {k: str(form.get(k) or "").strip() for k in ("name", "phone", "note")}

        qtys: dict[str, str] = {}

        async def again(error: str, status: int = 400) -> HTMLResponse:
            found = await brain().call("view_data", {"view_id": view_id}, seller_id=seller_id)
            if found.get("status") != "ok":
                return no_longer()
            view = found["view"]
            if is_shop(view):
                title = w(lang, "price_list") if (view.get("title") or "").strip().lower() in DEFAULT_TITLES else view["title"]
                return page(f"{view['business']} · {title}",
                            storefront_html(view, token, error=error, values=values, qtys=qtys, lang=lang), status,
                            headers=SHOP_HEADERS, lang=lang)
            return page(f"{view['title']} · {view['business']}", view_html(view, token, error=error, values=values), status)

        lines = []
        for key, raw in form.multi_items():
            if not key.startswith("q:"):
                continue
            try:
                qty = float(str(raw).replace(",", ".") or 0)
            except ValueError:
                return await again(w(lang, "e.number"))
            if qty > 0:
                lines.append({"item": key[2:][:64], "qty": min(qty, 999)})
                qtys[key[2:][:64]] = f"{min(qty, 999):g}"
        if str(form.get("website") or "").strip():          # a form filled by a script, not a person
            return page(w(lang, "thanks"), f'<div class="sheet"><div class="gone"><h1>{escape(w(lang, "thanks"))}</h1></div></div>', lang=lang)
        if not lines:
            return await again(w(lang, "e.none"))
        if len(lines) > 20:
            return await again(w(lang, "e.many"))
        if len(values["name"]) < 2 or len(values["phone"]) < 10:
            return await again(w(lang, "e.who"))
        fulfilment = "delivery" if str(form.get("fulfilment") or "") == "delivery" else "pickup"
        values["fulfilment"] = fulfilment
        values["slot"] = str(form.get("slot") or "")[:40]
        values["pay"] = str(form.get("pay") or "upi")
        values["address"] = str(form.get("address") or "").strip()[:240]
        held = await brain().call("order_request", {"view_id": view_id, "name": values["name"][:80], "phone": values["phone"][:20],
                                                    "lines": lines, "note": values["note"][:200] or None,
                                                    "fulfilment": fulfilment, "address": values["address"] or None,
                                                    "language": lang, "slot": str(form.get("slot") or "")[:40] or None,
                                                    "pay": str(form.get("pay") or "upi") if str(form.get("pay") or "upi")
                                                    in ("upi", "cash", "khata") else "upi"},
                                  seller_id=seller_id, channel="web", thread_key=f"page:{view_id}")
        if held.get("status") != "ok":
            if held.get("code") == "waiting" and held.get("page"):     # one is already waiting: show that one
                return keep_lang(RedirectResponse(held["page"], status_code=303), request, lang)
            return await again(refusal(held, lang), 400 if held.get("status") in ("invalid", "not_found") else 502)
        if notify:
            try:
                await notify(seller_id, {"text": held["owner_text"], "kind": "order_request"})
            except Exception:  # noqa: BLE001
                logger.exception("the owner could not be told about a page order")
        # The customer lands on their own order page, a link they keep; a refresh never sends twice.
        landed = RedirectResponse(held["request"]["page"], status_code=303)
        keep_last(landed, request, view_id, lines, values)
        return keep_lang(landed, request, lang)

    async def order_page(token: str, request: Request, notice: str | None = None, error: str | None = None,
                         status: int = 200, form_lang: Any = None) -> HTMLResponse:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "order":
            return no_longer(page_lang(request, None, form_lang))
        found = await brain().call("order_page_data", {"proposal_id": str(claim.get("p"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            if found.get("status") != "not_found":
                logger.warning("an order page could not be shown: %s", (found.get("problems") or [found.get("status")])[0])
            return no_longer(page_lang(request, None, form_lang))
        data = found["page"]
        lang = page_lang(request, data["shop"].get("language"), form_lang)
        title = w(lang, "order.no", n=data["order_no"]) if data.get("order_no") else w(lang, "order.yours")
        shown = page(f"{title} · {data['shop']['name']}", order_html(data, token, notice=notice, error=error, lang=lang), status,
                     headers={"Cache-Control": "no-store"}, lang=lang)
        return keep_lang(shown, request)

    @app.get("/o/{token}", include_in_schema=False)
    async def customer_order(token: str, request: Request) -> HTMLResponse:
        """The customer's own order page: where it stands, what is due, how to pay."""
        return await order_page(token, request)

    @app.post("/o/{token}/paid", include_in_schema=False)
    async def customer_paid(token: str, request: Request) -> HTMLResponse:
        """"I have paid": held for the owner to confirm against their UPI app. Nothing enters the books here."""
        claim = unsign(token, settings.share_secret)
        form = await request.form()
        lang = page_lang(request, None, form.get("l"))
        if not claim or claim.get("k") != "order":
            return no_longer(lang)
        ip = request.client.host if request.client else "?"
        if not allowed(f"ip:{ip}", MOST_SENDS["ip"]):
            return await order_page(token, request, error=w(lang, "e.tries"), status=429, form_lang=form.get("l"))
        told = await brain().call("payment_claim", {"proposal_id": str(claim.get("p")), "utr": str(form.get("utr") or "")[:40] or None},
                                  seller_id=str(claim.get("s")), channel="web", thread_key=f"order:{claim.get('p')}")
        if told.get("status") != "ok":
            return await order_page(token, request, error=refusal(told, lang), status=400, form_lang=form.get("l"))
        if notify:
            try:
                await notify(str(claim.get("s")), {"text": told["owner_text"], "kind": "payment_claim"})
            except Exception:  # noqa: BLE001
                logger.exception("the owner could not be told about a payment claim")
        return await order_page(token, request, notice=w(lang, "n.paid"), form_lang=form.get("l"))

    @app.post("/o/{token}/feedback", include_in_schema=False)
    async def customer_feedback(token: str, request: Request) -> HTMLResponse:
        """"How was it": kept for the owner only, and told to them now."""
        claim = unsign(token, settings.share_secret)
        form = await request.form()
        lang = page_lang(request, None, form.get("l"))
        if not claim or claim.get("k") != "order":
            return no_longer(lang)
        ip = request.client.host if request.client else "?"
        if not allowed(f"ip:{ip}", MOST_SENDS["ip"]):
            return await order_page(token, request, error=w(lang, "e.tries"), status=429, form_lang=form.get("l"))
        said = await brain().call("order_feedback", {"proposal_id": str(claim.get("p")), "good": str(form.get("good")) == "1",
                                                     "text": str(form.get("text") or "")[:200] or None},
                                  seller_id=str(claim.get("s")), channel="web", thread_key=f"order:{claim.get('p')}")
        if said.get("status") != "ok":
            return await order_page(token, request, error=refusal(said, lang), status=400, form_lang=form.get("l"))
        if notify:
            try:
                await notify(str(claim.get("s")), {"text": said["owner_text"], "kind": "feedback"})
            except Exception:  # noqa: BLE001
                logger.exception("the owner could not be told about a customer's word")
        return keep_lang(RedirectResponse(f"/o/{token}", status_code=303), request, lang)

    @app.get("/f/{token}", include_in_schema=False)
    async def stored_picture(token: str) -> Response:
        """A product's picture, through its signed link. A file never changes, so it may be cached for long."""
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "file":
            raise gone
        found = await brain().call("file_get", {"file_id": str(claim.get("f"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            raise gone
        headers = {**SAFE, "Content-Security-Policy": "default-src 'none'", "Cache-Control": "public, max-age=31536000, immutable"}
        if found.get("name"):           # an export: the browser saves it under its name instead of showing it
            plain = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in found["name"]).strip() or "download"
            headers["Content-Disposition"] = f'attachment; filename="{plain}"; filename*=UTF-8\'\'{quote(found["name"])}'
            headers["Cache-Control"] = "private, max-age=0"
        return Response(base64.b64decode(found["data_b64"]), media_type=found["mime"], headers=headers)

    async def bill_for(token: str) -> dict[str, Any]:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "bill":
            raise gone
        found = await brain().call("bill_data", {"order_id": str(claim.get("o"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            raise gone
        return found["bill"]

    @app.get("/bill/{token}.svg", include_in_schema=False)
    async def bill_picture(token: str) -> Response:
        return Response(bill_svg(await bill_for(token)), media_type="image/svg+xml", headers=SAFE)

    @app.get("/bill/{token}", include_in_schema=False)
    async def bill_page(token: str, request: Request) -> HTMLResponse:
        bill = await bill_for(token)
        lang = page_lang(request, bill.get("language"))
        shown = page(f"{bill.get('title') or 'Bill'} {bill.get('invoice_no') or ''} · {bill['business']}".strip(),
                     shop_invoice_html(bill, lang=lang), lang=lang)
        return keep_lang(shown, request)

    @app.get("/pay/{token}", include_in_schema=False)
    async def pay_page(token: str, request: Request) -> HTMLResponse:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "pay":
            raise gone
        payee, upi, amount = str(claim["pn"]), str(claim["pa"]), claim["am"]
        link = upi_link(upi, payee, amount)
        lang = page_lang(request, claim.get("l"))
        shown = page(f"{w(lang, 'payreq')} · {payee}", pay_html(payee, upi, amount, link, claim.get("to"), lang=lang), lang=lang)
        return keep_lang(shown, request)
