"""Held-out invoice layouts for the extraction eval.

The text-layer extractor was written while looking at the six layouts in render.py, so scoring it only on
those overstates how it does on a vendor it has never seen. These two layouts were written after the
extractor and are never used to tune it: labels sit above values instead of beside them, dates and the PO
are worded differently, and the second one has no line-item table at all. ``make eval`` reports their
score separately. Same synthetic invoices, same ground truth.
"""

from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas

W, H = LETTER
HOLDOUT_LAYOUTS = ("stacked", "narrative")
COUNT = 48


def _money(x: str) -> str:
    return f"{float(x):,.2f}"


def _date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B')} {d.year}"


def draw_stacked(inv: dict[str, Any], c: Canvas) -> None:
    """Header fields as a row of boxes with the label above the value; totals on the left."""
    m = 0.75 * inch
    y = H - m
    c.setFont("Courier-Bold", 13)
    c.drawString(m, y, inv["vendor_name"].upper())
    c.setFont("Courier", 8)
    c.drawString(m, y - 12, " / ".join([*inv["vendor_address"], f"EIN {inv['vendor_tax_id']}"]))
    c.drawString(m, y - 22, inv["vendor_email"])
    c.setFont("Courier-Bold", 11)
    c.drawRightString(W - m, y, "TAX INVOICE")
    boxes = [
        ("Reference", inv["invoice_number"]),
        ("Issued", _date(inv["invoice_date"])),
        ("Payment due", _date(inv["due_date"])),
        ("Your order", inv["po_reference_printed"] or "-"),
    ]
    bw = (W - 2 * m) / len(boxes)
    y -= 60
    for i, (k, v) in enumerate(boxes):
        x = m + i * bw
        c.rect(x, y - 22, bw - 4, 34, stroke=1, fill=0)
        c.setFont("Courier", 7)
        c.drawString(x + 4, y + 2, k)
        c.setFont("Courier-Bold", 9)
        c.drawString(x + 4, y - 12, v)
    y -= 60
    c.setFont("Courier-Bold", 8)
    for x, h in ((m, "Qty"), (m + 40, "Item"), (m + 300, "Each"), (W - m - 60, "Line total")):
        c.drawString(x, y, h)
    c.setFont("Courier", 8)
    for ln in inv["lines"]:
        y -= 13
        c.drawString(m, y, str(ln["quantity"]))
        c.drawString(m + 40, y, f"{ln['description'][:40]} ({ln.get('sku') or 'n/a'})")
        c.drawString(m + 300, y, _money(ln["unit_price"]))
        c.drawString(W - m - 60, y, _money(ln["amount"]))
    y -= 36
    for k, v in (
        ("Net", inv["subtotal"]),
        ("Sales tax", inv["tax"]),
        ("Carriage", inv["shipping"]),
        ("Amount payable USD", inv["total"]),
    ):
        c.setFont("Courier-Bold" if k.startswith("Amount") else "Courier", 9)
        c.drawString(m, y, f"{k:<20}{_money(v):>14}")
        y -= 12
    y -= 20
    c.setFont("Courier", 8)
    c.drawString(m, y, f"Pay by transfer to {inv['remit_bank_name']}, acct {inv['remit_account']}.")
    if inv["notes"]:
        c.drawString(m, y - 12, inv["notes"][:110])


def draw_narrative(inv: dict[str, Any], c: Canvas) -> None:
    """A letter-style invoice: no table, each line written out as a sentence."""
    m = 1.0 * inch
    y = H - m
    c.setFillColor(colors.HexColor("#0f766e"))
    c.setFont("Times-Bold", 18)
    c.drawString(m, y, inv["vendor_name"])
    c.setFillColor(colors.black)
    c.setFont("Times-Roman", 10)
    lines = [
        f"Federal tax number {inv['vendor_tax_id']}, {', '.join(inv['vendor_address'])}",
        "",
        "To the accounts payable team at Larkspur Components, Inc.,",
        "",
        f"Please find our invoice {inv['invoice_number']} of {_date(inv['invoice_date'])}"
        + (f" for purchase order {inv['po_reference_printed']}." if inv["po_reference_printed"] else "."),
        "We supplied the following:",
    ]
    for ln in inv["lines"]:
        lines.append(
            f"    {ln['quantity']} x {ln['description'][:44]} at ${_money(ln['unit_price'])} each, "
            f"${_money(ln['amount'])}"
        )
    lines += [
        "",
        f"Goods and services come to ${_money(inv['subtotal'])}, sales tax ${_money(inv['tax'])} and delivery "
        f"${_money(inv['shipping'])},",
        f"so the amount owed is ${_money(inv['total'])}, due on {_date(inv['due_date'])} ({inv['payment_terms']}).",
        "",
        f"Kindly remit to {inv['remit_bank_name']}, account number {inv['remit_account']}.",
    ]
    if inv["notes"]:
        lines += ["", inv["notes"][:120]]
    lines += ["", "With thanks,", f"Billing, {inv['vendor_email']}"]
    for i, text in enumerate(lines):
        c.drawString(m, y - 30 - i * 14, text)


def render(inv: dict[str, Any], layout: str) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=LETTER, invariant=1)
    c.setTitle(f"{inv['vendor_name']} {inv['invoice_number']}")
    (draw_stacked if layout == "stacked" else draw_narrative)(inv, c)
    c.showPage()
    c.save()
    return buf.getvalue()


def holdout_set(invoices: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str]]:
    digital = [x for x in invoices if "scanned" not in x["labels"]]
    picked = digital[:: max(1, len(digital) // COUNT)][:COUNT]
    return [(x, HOLDOUT_LAYOUTS[i % 2]) for i, x in enumerate(picked)]


def write(world_dir: Path, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    invoices = json.loads((world_dir / "invoices.json").read_text())
    rows = holdout_set(invoices)
    for inv, layout in rows:
        (out_dir / f"{inv['invoice_id']}-{layout}.pdf").write_bytes(render(inv, layout))
    return len(rows)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    print(write(root / "world", root / "holdout"), "held-out invoices written")
