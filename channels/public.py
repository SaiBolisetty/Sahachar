"""Pages someone opens from a link the owner forwarded: a shared list, a bill, a payment page,
a product's picture.

Whoever opens them has no account, so the link itself is the permission. It carries a token
this server signed; a token that was made up, altered or has expired opens nothing, and a
shared list also stops the moment the owner says so. The pages hold no script.
"""
from __future__ import annotations

import base64
from collections.abc import Callable
from html import escape
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response

from mcp_server.config import Settings
from mcp_server.sharing import bill_svg, unsign, upi_link
from mcp_server.util import inr

FONTS = ("https://fonts.googleapis.com/css2?family=Baloo+2:wght@600;700;800&family=Baloo+Tammudu+2:wght@600;700"
         "&family=Hind:wght@400;500;600&family=Hind+Guntur:wght@400;500;600&display=swap")
SAFE = {
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src https://fonts.gstatic.com; img-src 'self' data:"),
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
@media (max-width:560px){
 .band{padding:18px 18px 16px}.band h1{font-size:25px}.body{padding:4px 18px 18px}
 .wide thead{display:none}.wide tr{display:block;padding:12px 0;border-bottom:1px solid var(--line)}
 .wide tr:last-child{border-bottom:0}.wide td{display:flex;justify-content:space-between;gap:14px;padding:3px 0;border:0;text-align:right}
 .wide td::before{content:attr(data-label);color:var(--ink3);font-size:13px;text-align:left;font-weight:400}
 .wide td:empty{display:none}
}
"""


def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f'<title>{escape(title)}</title><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
        f'<link rel="stylesheet" href="{FONTS}"><style>{STYLE}</style></head><body><main>{body}</main></body></html>',
        status_code=status, headers=SAFE)


def band(business: str, title: str, sub: str | None = None) -> str:
    return (f'<div class="band"><div class="biz">{escape(business)}</div><h1>{escape(title)}</h1>'
            + (f'<div class="sub">{escape(sub)}</div>' if sub else "") + '<span class="bar"></span></div>')


def table(section: dict[str, Any], order_phone: str | None, business: str) -> str:
    """One section of a view as a table. On a phone a wide table turns into a stack of labelled rows."""
    columns, align = section.get("columns") or [], section.get("align") or ""
    out = [f"<h2>{escape(section['heading'])}</h2>" if section.get("heading") else ""]
    out.append(f'<table class="{"wide" if len(columns) > 3 else "one" if len(columns) <= 1 else ""}">')
    if columns:
        out.append("<thead><tr>" + "".join(
            f'<th class="{"r" if align[i:i + 1] == "r" else ""}">{escape(c)}</th>' for i, c in enumerate(columns)) + "</tr></thead>")
    out.append("<tbody>")
    for row in section["rows"]:
        cells = []
        for i, cell in enumerate(row):
            extra = ""
            if order_phone and i == len(row) - 1:
                ask = f"https://wa.me/{order_phone}?text={quote('I would like to order: ' + str(row[0]), safe='')}"
                extra = f'<a class="order" href="{escape(ask, quote=True)}" rel="noopener">Order</a>'
            label = f' data-label="{escape(columns[i], quote=True)}"' if i < len(columns) else ""
            kind = "r" if align[i:i + 1] == "r" else ("lead" if i == 0 else "")
            cells.append(f'<td class="{kind}"{label}>{escape(str(cell))}{extra}</td>')
        out.append("<tr>" + "".join(cells) + "</tr>")
    return "".join(out) + "</tbody></table>"


def catalogue(section: dict[str, Any], order_phone: str | None) -> str:
    """A price list with pictures: one card per item, the photo above the name and the price."""
    out = [f"<h2>{escape(section['heading'])}</h2>" if section.get("heading") else "", '<div class="catalogue">']
    for row, picture in zip(section["rows"], section.get("images") or []):
        name, rest = str(row[0]), [str(cell) for cell in row[1:] if cell]
        shown = (f'<img src="{escape(picture, quote=True)}" alt="" loading="lazy">' if picture
                 else f'<div class="nopic">{escape(name[:1].upper())}</div>')
        ask = ""
        if order_phone:
            link = f"https://wa.me/{order_phone}?text={quote('I would like to order: ' + name, safe='')}"
            ask = f'<a class="order" href="{escape(link, quote=True)}" rel="noopener">Order</a>'
        out.append(f'<div class="item"><div class="pic">{shown}</div><div class="name">{escape(name)}</div>'
                   f'<div class="cost"><span>{escape(" · ".join(rest))}</span>{ask}</div></div>')
    return "".join(out) + "</div>"


def view_html(view: dict[str, Any]) -> str:
    body = [band(view["business"], view["title"], view.get("subtitle")), '<div class="body">']
    if view.get("note"):
        body.append(f'<div class="note">{escape(view["note"])}</div>')
    body += [catalogue(section, view.get("order_phone")) if section.get("images")
             else table(section, view.get("order_phone"), view["business"]) for section in view["sections"] if section["rows"]]
    if view.get("summary"):
        body.append('<div class="sums">' + "".join(
            f"<div><span>{escape(label)}</span><span>{escape(value)}</span></div>" for label, value in view["summary"]) + "</div>")
    body.append("</div>")
    return (f'<div class="sheet">{"".join(body)}</div>'
            f'<p class="foot">As of {escape(view["updated"])}. Shared by {escape(view["business"])} with Sahachar.</p>')


def add_public_pages(app: FastAPI, settings: Settings, brain: Callable[[], Any]) -> None:
    gone = HTTPException(404, "This link is not valid, or it has expired. Ask the shop for a new one.")

    def no_longer() -> HTMLResponse:
        return page("Not available", '<div class="sheet"><div class="gone"><h1>This link no longer works</h1>'
                    "<p>It was stopped or has run out. Ask the shop for a new one.</p></div></div>", 410)

    @app.get("/v/{token}", include_in_schema=False)
    async def shared_view(token: str) -> HTMLResponse:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "view":
            return no_longer()
        found = await brain().call("view_data", {"view_id": str(claim.get("v"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            return no_longer()
        return page(f"{found['view']['title']} · {found['view']['business']}", view_html(found["view"]))

    @app.get("/f/{token}", include_in_schema=False)
    async def stored_picture(token: str) -> Response:
        """A product's picture, through its signed link. A file never changes, so it may be cached for long."""
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "file":
            raise gone
        found = await brain().call("file_get", {"file_id": str(claim.get("f"))}, seller_id=str(claim.get("s")))
        if found.get("status") != "ok":
            raise gone
        return Response(base64.b64decode(found["data_b64"]), media_type=found["mime"], headers={
            **SAFE, "Content-Security-Policy": "default-src 'none'", "Cache-Control": "public, max-age=31536000, immutable"})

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
    async def bill_page(token: str) -> HTMLResponse:
        bill = await bill_for(token)
        return page(f"Bill from {bill['business']}", f'<div class="sheet">{bill_svg(bill)}</div>')

    @app.get("/pay/{token}", include_in_schema=False)
    async def pay_page(token: str) -> HTMLResponse:
        claim = unsign(token, settings.share_secret)
        if not claim or claim.get("k") != "pay":
            raise gone
        payee, upi, amount = str(claim["pn"]), str(claim["pa"]), claim["am"]
        link = upi_link(upi, payee, amount)
        return page(f"Pay {payee}", (
            f'<div class="sheet">{band("Payment to", payee)}<div class="body">'
            f'<p class="amount">{escape(inr(amount))}</p>'
            f'<a class="pay" href="{escape(link, quote=True)}">Pay with a UPI app</a>'
            f'<p class="center" style="margin:20px 0 0;color:var(--ink3)">or pay to this UPI id</p>'
            f'<p class="center upi" style="margin:2px 0 0">{escape(upi)}</p></div></div>'
            '<p class="foot">This page only opens your own UPI app with the details filled in. '
            "Check the name it shows before you pay.</p>"))
