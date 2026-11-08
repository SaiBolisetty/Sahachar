"""Things the owner forwards to a customer: a WhatsApp link with the message already typed,
a bill drawn from the records, and a payment page.

Bill and payment pages are opened by customers, who have no account. Each link carries a
signed token, so only links this server made will open, and a link cannot be altered to show
another amount, another payee or another business's order.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from html import escape
from typing import Any
from urllib.parse import quote

from .util import inr, number_key

LINK_LIFE = 45 * 24 * 3600      # seconds a bill or payment link keeps working
RUPEES = re.compile(
    r"(?:₹|\brs\.?|\binr)\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:/-|rupees?\b|rupayalu|rupaye|రూపాయ|रुपय|रुपए)",
    re.IGNORECASE)


def rupee_amounts(text: str) -> set[str]:
    """The rupee figures a piece of writing states, as plain digits."""
    return {number_key((a or b).replace(",", "")) for a, b in RUPEES.findall(text or "")}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign(payload: dict[str, Any], secret: str, life: int = LINK_LIFE) -> str:
    body = _b64(json.dumps({**payload, "x": int(time.time()) + life}, separators=(",", ":"), ensure_ascii=False).encode())
    return body + "." + _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()[:18])


def unsign(token: str, secret: str) -> dict[str, Any] | None:
    """The payload of a link this server signed and that has not expired. Anything else is None."""
    body, _, mark = (token or "").partition(".")
    expected = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()[:18])
    if not body or not hmac.compare_digest(expected, mark):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) and int(payload.get("x") or 0) >= time.time() else None


def whatsapp_link(phone_digits: str | None, text: str) -> str:
    """Opens WhatsApp with the message typed in. With no number the owner picks the contact."""
    return f"https://wa.me/{phone_digits or ''}?text={quote(text, safe='')}"


def upi_link(upi_id: str, name: str, amount: Any = None, note: str | None = None) -> str:
    """The standard UPI payment request. Any UPI app opens it with the payee and amount filled in."""
    parts = [f"pa={quote(upi_id, safe='@.-_')}", f"pn={quote(name, safe='')}"]
    if amount is not None:
        parts.append(f"am={number_key(amount)}")
    parts.append("cu=INR")
    if note:
        parts.append(f"tn={quote(note[:60], safe='')}")
    return "upi://pay?" + "&".join(parts)


def bill_text(b: dict[str, Any]) -> str:
    """The bill as plain text, ready to paste into a chat. Every figure is from the records."""
    out = [b["business"], f"Bill #{b['order_no']} · {b['date']}"]
    if b.get("customer"):
        out.append(b["customer"])
    out.append("")
    out += [f"{line['qty']} {line['name']} × {inr(line['unit_price'])} = {inr(line['total'])}" for line in b["lines"]]
    out.append("")
    if float(b["discount"]):
        out.append(f"Discount −{inr(b['discount'])}")
    if float(b["delivery"]):
        out.append(f"Delivery {inr(b['delivery'])}")
    out.append(f"Total {inr(b['total'])}")
    if float(b["paid"]):
        out.append(f"Paid {inr(b['paid'])}")
    out.append(f"Balance {inr(b['balance'])}" if float(b["balance"]) > 0 else "Fully paid. Thank you!")
    if b.get("upi_id") and float(b["balance"]) > 0:
        out.append(f"UPI: {b['upi_id']}")
    return "\n".join(out)


def bill_svg(b: dict[str, Any]) -> str:
    """The same bill as a picture. Text only, so it is sharp at any size and holds no script."""
    rows = [(f"{line['qty']} {line['name']}", f"× {inr(line['unit_price'])}", inr(line["total"])) for line in b["lines"]]
    sums = []
    if float(b["discount"]):
        sums.append(("Discount", "−" + inr(b["discount"]), False))
    if float(b["delivery"]):
        sums.append(("Delivery", inr(b["delivery"]), False))
    sums.append(("Total", inr(b["total"]), True))
    if float(b["paid"]):
        sums.append(("Paid", inr(b["paid"]), False))
    sums.append(("Balance", inr(b["balance"]), True) if float(b["balance"]) > 0 else ("Fully paid", "Thank you!", True))
    asks = bool(b.get("upi_id")) and float(b["balance"]) > 0
    height = 250 + 44 * len(rows) + 40 * len(sums) + (50 if asks else 0)

    def t(value: Any) -> str:
        return escape(str(value), quote=True)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="720" height="{height}" viewBox="0 0 720 {height}" '
        "font-family=\"'Noto Sans','Segoe UI','Nirmala UI',Arial,sans-serif\">",
        f'<rect width="720" height="{height}" fill="#ffffff"/>',
        '<rect width="720" height="10" fill="#FFC21A"/>',
        f'<text x="40" y="70" font-size="34" font-weight="700" fill="#1A1611">{t(b["business"])}</text>',
        f'<text x="40" y="108" font-size="20" fill="#72695D">Bill #{t(b["order_no"])} · {t(b["date"])}</text>',
        f'<text x="40" y="150" font-size="24" fill="#1A1611">{t(b.get("customer") or "")}</text>',
        '<line x1="40" y1="172" x2="680" y2="172" stroke="#ECE6DA" stroke-width="2"/>',
    ]
    y = 214
    for what, price, total in rows:
        out.append(f'<text x="40" y="{y}" font-size="22" fill="#1A1611">{t(what)}</text>')
        out.append(f'<text x="470" y="{y}" font-size="20" fill="#72695D" text-anchor="end">{t(price)}</text>')
        out.append(f'<text x="680" y="{y}" font-size="22" fill="#1A1611" text-anchor="end">{t(total)}</text>')
        y += 44
    out.append(f'<line x1="40" y1="{y - 18}" x2="680" y2="{y - 18}" stroke="#ECE6DA" stroke-width="2"/>')
    y += 22
    for label, value, strong in sums:
        weight, size = ("700", 26) if strong else ("400", 22)
        out.append(f'<text x="470" y="{y}" font-size="{size}" font-weight="{weight}" fill="#1A1611" text-anchor="end">{t(label)}</text>')
        out.append(f'<text x="680" y="{y}" font-size="{size}" font-weight="{weight}" fill="#1A1611" text-anchor="end">{t(value)}</text>')
        y += 40
    if asks:
        out.append(f'<text x="40" y="{y + 14}" font-size="20" fill="#1D3A8A">Pay by UPI: {t(b["upi_id"])}</text>')
    return "\n".join(out) + "\n</svg>"
