"""The books as a file: sales, money in and out, and the GST register, for an accountant or for
the owner's own Excel. Every row is read from the records. The file is kept for a week under the
same row-level security as everything else and handed over as a signed link."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..gst import invoice_label
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import WhenError, parse_day
from ..util import inr, jsonable, qty_str
from ..xlsx import workbook
from .files_tools import file_path
from .share_tools import business_name

Kind = Literal["sales", "money", "gst", "all"]
KEEP_DAYS = 7


class ExportArgs(BaseModel):
    kind: Kind = Field("all", description=(
        "sales: every order with its total, what was paid and the invoice number. money: every rupee in and out. "
        "gst: the invoice register with taxable value and tax, plus a summary by rate. all: the three together."))
    date_from: str | None = Field(None, description="Start of the period, a date or words (1 November, last month). "
                                                    "Default: the first of this month.")
    date_to: str | None = Field(None, description="End of the period. Default: today.")


def _day(sc: SellerCtx, text: str | None, default: date) -> date:
    if not text:
        return default
    try:
        return parse_day(text, sc.now)
    except WhenError as e:
        raise ToolProblem("invalid", f"I could not read the date '{text}': {e}") from e


def _num(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


async def sales_rows(sc: SellerCtx, lo: datetime, hi: datetime) -> list[list[Any]]:
    rows = await sc.conn.fetch(
        "select o.order_no, o.placed_at, o.status, o.due_at, c.name as customer, c.phone,"
        " (select string_agg(l.description || ' x ' || trim(to_char(l.qty, 'FM999999990.###')), ', ' order by l.id)"
        "    from order_lines l where l.order_id = o.id) as what,"
        " o.subtotal_inr, o.discount_inr, o.delivery_inr, o.total_inr,"
        " coalesce(b.paid_inr, 0) as paid, coalesce(b.balance_inr, o.total_inr) as balance, inv.fy, inv.number"
        " from orders o left join entities c on c.id = o.customer_entity_id"
        " left join order_balances b on b.order_id = o.id left join invoices inv on inv.order_id = o.id"
        " where o.placed_at >= $1 and o.placed_at < $2 order by o.placed_at", lo, hi)
    tz = sc.now.tzinfo
    out: list[list[Any]] = [["Order", "Date", "Customer", "Phone", "Items", "Subtotal", "Discount", "Delivery", "Total",
                             "Paid", "Balance", "Status", "Invoice"]]
    for r in rows:
        out.append([f"#{r['order_no']}", r["placed_at"].astimezone(tz).date().isoformat(), r["customer"] or "", r["phone"] or "",
                    r["what"] or "", _num(r["subtotal_inr"]), _num(r["discount_inr"]), _num(r["delivery_inr"]),
                    _num(r["total_inr"]), _num(r["paid"]), _num(r["balance"]), r["status"].replace("_", " "),
                    invoice_label(None, r["fy"], r["number"]) if r["number"] else ""])
    return out


async def money_rows(sc: SellerCtx, lo: datetime, hi: datetime) -> list[list[Any]]:
    rows = await sc.conn.fetch(
        "select l.occurred_at, l.direction, l.amount_inr, l.category, l.method, l.note, c.name as who, o.order_no"
        " from ledger_live l left join entities c on c.id = l.counterparty_entity_id left join orders o on o.id = l.order_id"
        " where l.occurred_at >= $1 and l.occurred_at < $2 order by l.occurred_at", lo, hi)
    tz = sc.now.tzinfo
    out: list[list[Any]] = [["Date", "In or out", "Amount", "For", "How", "Who", "Order", "Note"]]
    for r in rows:
        out.append([r["occurred_at"].astimezone(tz).date().isoformat(), "In" if r["direction"] == "in" else "Out",
                    _num(r["amount_inr"]), (r["category"] or "").replace("_", " "), (r["method"] or "").upper(),
                    r["who"] or "", f"#{r['order_no']}" if r["order_no"] else "", r["note"] or ""])
    return out


async def gst_rows(sc: SellerCtx, lo: datetime, hi: datetime) -> tuple[list[list[Any]], list[list[Any]]]:
    rows = await sc.conn.fetch(
        "select inv.fy, inv.number, inv.issued_at, inv.snapshot from invoices inv"
        " where inv.issued_at >= $1 and inv.issued_at < $2 order by inv.fy, inv.number", lo, hi)
    tz = sc.now.tzinfo
    register: list[list[Any]] = [["Invoice", "Date", "Customer", "Customer GSTIN", "Place of supply", "Taxable value",
                                  "CGST", "SGST", "IGST", "Total"]]
    by_rate: dict[str, dict[str, Decimal]] = {}
    for r in rows:
        s = r["snapshot"] or {}
        tax = s.get("tax") or {}
        totals = tax.get("totals") or {}
        register.append([invoice_label(s.get("prefix"), r["fy"], r["number"]), r["issued_at"].astimezone(tz).date().isoformat(),
                         s.get("customer") or "", s.get("customer_gstin") or "", s.get("place_of_supply") or "",
                         _num(Decimal(str(totals.get("taxable", s.get("total", 0))))), _num(Decimal(str(totals.get("cgst", 0)))),
                         _num(Decimal(str(totals.get("sgst", 0)))), _num(Decimal(str(totals.get("igst", 0)))),
                         _num(Decimal(str(s.get("total", 0))))])
        for line in tax.get("lines") or []:
            key = f"{line.get('rate', 'none')}%" if line.get("rate") is not None else "no rate"
            acc = by_rate.setdefault(key, {"taxable": Decimal(0), "cgst": Decimal(0), "sgst": Decimal(0), "igst": Decimal(0)})
            for k in acc:
                acc[k] += Decimal(str(line.get(k, 0)))
    summary: list[list[Any]] = [["GST rate", "Taxable value", "CGST", "SGST", "IGST"]]
    for key in sorted(by_rate, key=lambda k: (k == "no rate", k)):
        acc = by_rate[key]
        summary.append([key, _num(acc["taxable"]), _num(acc["cgst"]), _num(acc["sgst"]), _num(acc["igst"])])
    return register, summary


def csv_bytes(rows: list[list[Any]]) -> bytes:
    import csv
    import io
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return ("﻿" + out.getvalue()).encode("utf-8")      # the mark makes Excel read the Indian names right


async def keep_file(sc: SellerCtx, name: str, mime: str, data: bytes) -> str:
    await sc.conn.execute("delete from files where kind = 'export' and expires_at < now()")
    return str(await sc.conn.fetchval(
        "insert into files (seller_id, kind, mime, bytes, size, name, expires_at)"
        " values ($1, 'export', $2, $3, $4, $5, now() + make_interval(days => $6)) returning id",
        sc.seller_id, mime, data, len(data), name, KEEP_DAYS))


@tool("export_books", model=ExportArgs, kind="read",
      description="""The owner's books as files to download: an Excel workbook and a CSV, for the owner or
      their accountant. Sales (orders with totals, payments and invoice numbers), money in and out, and the
      GST register with a summary by rate. Give the period in the owner's words. Every figure is from the
      records. Say that the links work for a week.""")
async def export_books(sc: SellerCtx, a: ExportArgs) -> dict[str, Any]:
    today = sc.now.date()
    first = _day(sc, a.date_from, today.replace(day=1))
    last = _day(sc, a.date_to, today)
    if last < first:
        first, last = last, first
    if (last - first).days > 400:
        raise ToolProblem("invalid", "One export covers up to a year. Ask for a shorter period.")
    tz = sc.now.tzinfo
    lo = datetime.combine(first, time(0, 0), tz)
    hi = datetime.combine(last + timedelta(days=1), time(0, 0), tz)
    kinds = ["sales", "money", "gst"] if a.kind == "all" else [a.kind]
    sheets: list[tuple[str, list[list[Any]]]] = []
    counts: dict[str, int] = {}
    for kind in kinds:
        if kind == "sales":
            rows = await sales_rows(sc, lo, hi)
            sheets.append(("Sales", rows))
        elif kind == "money":
            rows = await money_rows(sc, lo, hi)
            sheets.append(("Money", rows))
        else:
            rows, summary = await gst_rows(sc, lo, hi)
            sheets.append(("GST register", rows))
            sheets.append(("GST by rate", summary))
        counts[kind] = len(rows) - 1
    if not any(counts.values()):
        raise ToolProblem("invalid", f"There is nothing in the records between {first:%d %b %Y} and {last:%d %b %Y} to export.")
    stem = f"{business_name(sc)} {'books' if a.kind == 'all' else a.kind} {first:%Y-%m-%d} to {last:%Y-%m-%d}"
    stem = "".join(ch for ch in stem if ch.isalnum() or ch in " -_.")[:80]
    files = [{"name": stem + ".xlsx", "kind": "excel",
              "link": file_path(sc, await keep_file(
                  sc, stem + ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", workbook(sheets)))}]
    if a.kind != "all":
        files.append({"name": stem + ".csv", "kind": "csv",
                      "link": file_path(sc, await keep_file(sc, stem + ".csv", "text/csv", csv_bytes(sheets[0][1])))})
    base = sc.app.settings.public_url or ""
    for f in files:
        f["url"] = base + f["link"] if base else f["link"]
    said = ", ".join(f"{n} {k} row{'s' if n != 1 else ''}" for k, n in counts.items())
    return {"status": "ok", "export": jsonable({
        "kind": a.kind, "from": first.isoformat(), "to": last.isoformat(), "rows": counts, "files": files,
        "keeps_days": KEEP_DAYS}),
        "says": f"Books from {first:%d %b} to {last:%d %b %Y} are ready to download ({said}). The links work for {KEEP_DAYS} days."}


def total_text(value: Any) -> str:
    return inr(value)


__all__ = ["export_books", "csv_bytes", "qty_str", "total_text"]
