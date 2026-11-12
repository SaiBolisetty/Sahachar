"""GST arithmetic for invoices.

A price in this product is what the customer pays, the way a small shop quotes it, so the tax
sits inside the price: taxable value = price / (1 + rate). Within the state the tax is split in
half between CGST and SGST; across states it is all IGST. Nothing here reads the database.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
RATES = (Decimal("0"), Decimal("0.25"), Decimal("3"), Decimal("5"), Decimal("12"), Decimal("18"), Decimal("28"))
PAISA = Decimal("0.01")

# State codes, the first two digits of a GSTIN: the place of business, and so the place of supply
# when the customer's own state is not known.
STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
}


def valid_fssai(text: Any) -> str | None:
    """An FSSAI licence or registration number: fourteen digits, spaces allowed when spoken or typed."""
    digits = re.sub(r"[\s-]", "", str(text or ""))
    return digits if re.fullmatch(r"[12]\d{13}", digits) else None


def since_year(text: Any) -> str | None:
    """The year a shop began, from "2019", "since 2019" or "2019 nunchi"."""
    found = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", str(text or ""))
    return found.group(1) if found else None


def valid_gstin(text: Any) -> str | None:
    """The GSTIN in its standard form, or None when the text is not one."""
    value = re.sub(r"\s", "", str(text or "")).upper()
    return value if GSTIN.match(value) else None


def state_of(gstin: str | None) -> str | None:
    code = (gstin or "")[:2]
    return STATES.get(code)


def rate_of(value: Any) -> Decimal | None:
    """A GST rate as a percentage: 5, "5", "5%", "12 %" and 0.05 all give 5. Unknown rates are None."""
    if value is None or value == "":
        return None
    text = str(value).strip().rstrip("%").strip()
    try:
        rate = Decimal(text)
    except Exception:  # noqa: BLE001
        return None
    if 0 < rate < 1:
        rate = rate * 100
    return rate if rate in RATES else None


def financial_year(day: date) -> str:
    """Indian financial years run April to March: 9 Nov 2026 is in 26-27."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def paisa(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(PAISA, rounding=ROUND_HALF_UP)


def inside(amount: Any, rate: Decimal, interstate: bool = False) -> dict[str, Decimal]:
    """The tax inside an amount the customer pays. Returns taxable, cgst, sgst, igst and tax, in paise."""
    total = paisa(amount)
    taxable = paisa(total / (1 + rate / 100))
    tax = total - taxable
    if interstate:
        return {"taxable": taxable, "cgst": Decimal("0.00"), "sgst": Decimal("0.00"), "igst": tax, "tax": tax, "rate": rate}
    half = paisa(tax / 2)
    return {"taxable": taxable, "cgst": half, "sgst": tax - half, "igst": Decimal("0.00"), "tax": tax, "rate": rate}


def invoice_label(prefix: str | None, fy: str, number: int) -> str:
    """INV/26-27/0007: a prefix the owner may choose, the year the number belongs to, the number."""
    head = (prefix or "INV").strip().strip("/-") or "INV"
    return f"{head}/{fy}/{number:04d}"
