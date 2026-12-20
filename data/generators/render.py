"""Render the synthetic invoices as PDFs: six vendor layouts, and image-only "scanned" copies.

Layouts differ the way real vendor invoices do: label wording ("Invoice #", "Invoice No.", "Bill number"),
date formats (ISO, US, European, spelled-out), where the PO reference sits, column order, and whether totals
are labelled "Amount due" or "Balance". Scanned invoices are rasterized, tilted, noised and saved with no text
layer, so only an extractor that reads images can get their fields.

Digital PDFs are byte-for-byte reproducible on any platform: reportlab runs in invariant mode. Scans are
reproducible on one platform (the noise is seeded), but pdfium's rasterizing and the JPEG encoder differ
between platforms, so CI checks their structure instead (check_reproducible.py).
"""

from __future__ import annotations

import io
import json
import random
from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas

BUYER = ["Larkspur Components, Inc.", "Attn: Accounts Payable", "1200 Foundry Road", "Dayton, OH 45402"]
W, H = LETTER


def fmt_date(iso: str, style: str) -> str:
    d = date.fromisoformat(iso)
    return {
        "iso": d.isoformat(),
        "us": d.strftime("%m/%d/%Y"),
        "eu": d.strftime("%d.%m.%Y"),
        "long": d.strftime("%B %d, %Y").replace(" 0", " "),
        "short": d.strftime("%d-%b-%Y"),
    }[style]


def m(x: str | float) -> str:
    return f"{float(x):,.2f}"


class Layout:
    """Template parameters; one per vendor template."""

    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


LAYOUTS = {
    "classic": Layout(
        font="Helvetica",
        bold="Helvetica-Bold",
        title="INVOICE",
        num_label="Invoice #",
        date_label="Invoice Date",
        due_label="Due Date",
        po_label="PO Number",
        date_style="us",
        total_label="Total Due",
        accent=colors.HexColor("#1f3a5f"),
        cols=("desc", "qty", "price", "amt"),
    ),
    "modern": Layout(
        font="Helvetica",
        bold="Helvetica-Bold",
        title="Invoice",
        num_label="Invoice No.",
        date_label="Issued",
        due_label="Payment due",
        po_label="Your order",
        date_style="long",
        total_label="Amount due",
        accent=colors.HexColor("#0f766e"),
        cols=("desc", "qty", "price", "amt"),
    ),
    "ledger": Layout(
        font="Courier",
        bold="Courier-Bold",
        title="TAX INVOICE",
        num_label="INVOICE NUMBER",
        date_label="INVOICE DATE",
        due_label="DUE",
        po_label="CUST PO",
        date_style="iso",
        total_label="BALANCE DUE",
        accent=colors.black,
        cols=("sku", "desc", "qty", "price", "amt"),
    ),
    "compact": Layout(
        font="Times-Roman",
        bold="Times-Bold",
        title="Bill",
        num_label="Bill number",
        date_label="Bill date",
        due_label="Pay by",
        po_label="Purchase order",
        date_style="short",
        total_label="Total",
        accent=colors.HexColor("#7c2d12"),
        cols=("qty", "desc", "price", "amt"),
    ),
    "european": Layout(
        font="Helvetica",
        bold="Helvetica-Bold",
        title="INVOICE",
        num_label="Invoice no.",
        date_label="Date",
        due_label="Due date",
        po_label="Order ref.",
        date_style="eu",
        total_label="Invoice total (USD)",
        accent=colors.HexColor("#4338ca"),
        cols=("desc", "qty", "price", "amt"),
    ),
    "statement": Layout(
        font="Helvetica",
        bold="Helvetica-Bold",
        title="INVOICE / STATEMENT",
        num_label="Document",
        date_label="Date",
        due_label="Terms due",
        po_label="P.O.",
        date_style="us",
        total_label="PLEASE PAY",
        accent=colors.HexColor("#374151"),
        cols=("desc", "sku", "qty", "price", "amt"),
    ),
}


def draw(inv: dict[str, Any], c: Canvas) -> None:
    L = LAYOUTS[inv["template"]]
    margin = 0.7 * inch
    y = H - margin
    # Vendor block
    c.setFillColor(L.accent)
    c.setFont(L.bold, 16)
    c.drawString(margin, y - 4, inv["vendor_name"])
    c.setFillColor(colors.black)
    c.setFont(L.font, 9)
    for i, line in enumerate([*inv["vendor_address"], f"Tax ID {inv['vendor_tax_id']}", inv["vendor_email"]]):
        c.drawString(margin, y - 20 - i * 11, line)
    # Title and header fields, right side
    c.setFont(L.bold, 20 if len(L.title) < 10 else 14)
    c.setFillColor(L.accent)
    c.drawRightString(W - margin, y - 4, L.title)
    c.setFillColor(colors.black)
    fields = [
        (L.num_label, inv["invoice_number"]),
        (L.date_label, fmt_date(inv["invoice_date"], L.date_style)),
        (L.due_label, fmt_date(inv["due_date"], L.date_style)),
        ("Terms", inv["payment_terms"]),
    ]
    if inv["po_reference_printed"] and inv["template"] not in ("compact",):
        fields.append((L.po_label, inv["po_reference_printed"]))
    for i, (k, v) in enumerate(fields):
        yy = y - 26 - i * 13
        c.setFont(L.font, 9)
        c.drawRightString(W - margin - 95, yy, f"{k}:")
        c.setFont(L.bold, 9)
        c.drawRightString(W - margin, yy, v)
    # Bill-to
    y -= 120
    c.setFont(L.bold, 9)
    c.drawString(margin, y, "Bill to" if inv["template"] != "ledger" else "SOLD TO")
    c.setFont(L.font, 9)
    for i, line in enumerate(BUYER):
        c.drawString(margin, y - 12 - i * 11, line)
    if inv["po_reference_printed"] and inv["template"] == "compact":
        c.setFont(L.bold, 9)
        c.drawString(W / 2, y, f"{L.po_label}: {inv['po_reference_printed']}")
    # Line items
    y -= 75
    widths = {"sku": 90, "desc": 230, "qty": 45, "price": 75, "amt": 80}
    heads = {"sku": "Item", "desc": "Description", "qty": "Qty", "price": "Unit price", "amt": "Amount"}
    cols = [col for col in L.cols if col != "sku" or any(ln.get("sku") for ln in inv["lines"])]
    total_w = sum(widths[col] for col in cols)
    scale = (W - 2 * margin) / total_w
    xs, x = [], margin
    for col in cols:
        xs.append(x)
        x += widths[col] * scale
    c.setFillColor(L.accent)
    c.rect(margin, y - 4, W - 2 * margin, 16, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont(L.bold, 9)
    for col, x0 in zip(cols, xs, strict=True):
        if col in ("qty", "price", "amt"):
            c.drawRightString(x0 + widths[col] * scale - 4, y, heads[col])
        else:
            c.drawString(x0 + 4, y, heads[col])
    c.setFillColor(colors.black)
    c.setFont(L.font, 9)
    for ln in inv["lines"]:
        y -= 16
        vals = {
            "sku": ln.get("sku") or "",
            "desc": ln["description"][:48],
            "qty": str(ln["quantity"]),
            "price": m(ln["unit_price"]),
            "amt": m(ln["amount"]),
        }
        for col, x0 in zip(cols, xs, strict=True):
            if col in ("qty", "price", "amt"):
                c.drawRightString(x0 + widths[col] * scale - 4, y, vals[col])
            else:
                c.drawString(x0 + 4, y, vals[col])
    # Totals
    y -= 28
    c.line(W / 2, y + 14, W - margin, y + 14)
    rows = [("Subtotal", inv["subtotal"]), ("Sales tax" if inv["template"] != "european" else "Tax", inv["tax"])]
    if float(inv["shipping"]):
        rows.append(("Freight" if inv["template"] in ("ledger", "statement") else "Shipping", inv["shipping"]))
    rows.append((L.total_label, inv["total"]))
    for i, (k, v) in enumerate(rows):
        last = i == len(rows) - 1
        c.setFont(L.bold if last else L.font, 10 if last else 9)
        c.drawRightString(W - margin - 95, y - i * 14, k)
        c.drawRightString(W - margin, y - i * 14, ("$" if last else "") + m(v))
    # Remittance and notes
    y -= 14 * len(rows) + 30
    c.setFont(L.bold, 9)
    c.drawString(margin, y, "Remit payment to" if inv["template"] != "ledger" else "REMIT TO")
    c.setFont(L.font, 9)
    c.drawString(margin, y - 12, inv["remit_bank_name"])
    c.drawString(margin, y - 23, f"Account {inv['remit_account']}")
    if inv["notes"]:
        c.setFont(L.font, 8)
        words, line, yy = inv["notes"].split(), "", y - 48
        for wd in words:
            if c.stringWidth(line + " " + wd, L.font, 8) > W - 2 * margin:
                c.drawString(margin, yy, line)
                yy -= 10
                line = wd
            else:
                line = (line + " " + wd).strip()
        c.drawString(margin, yy, line)


def render_pdf(inv: dict[str, Any]) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=LETTER, invariant=1)
    c.setTitle(f"{inv['vendor_name']} {inv['invoice_number']}")
    draw(inv, c)
    c.showPage()
    c.save()
    return buf.getvalue()


def scan(pdf: bytes, seed: int) -> bytes:
    """Rasterize, tilt, add noise and save as an image-only PDF (no text layer)."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    rng = random.Random(seed)
    page = pdfium.PdfDocument(pdf)[0]
    img = page.render(scale=130 / 72).to_pil().convert("L")
    img = img.rotate(rng.uniform(-1.4, 1.4), resample=Image.Resampling.BICUBIC, expand=False, fillcolor=255)
    px = img.load()
    assert px is not None
    w, h = img.size
    for _ in range(w * h // 180):  # speckle
        x, y = rng.randrange(w), rng.randrange(h)
        px[x, y] = rng.choice((0, 90, 160))
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    out = io.BytesIO()
    fixed = "D:20261201000000Z"
    img.save(out, "PDF", resolution=130.0, quality=70, creationDate=fixed, modDate=fixed, producer="scanner")
    return out.getvalue()


def write(world_dir: Path) -> int:
    invoices = json.loads((world_dir / "invoices.json").read_text())
    out = world_dir / "pdf"
    out.mkdir(exist_ok=True)
    for n, inv in enumerate(invoices):
        pdf = render_pdf(inv)
        if "scanned" in inv["labels"]:
            pdf = scan(pdf, seed=n)
        (out / f"{inv['invoice_id']}.pdf").write_bytes(pdf)
    return len(invoices)


if __name__ == "__main__":
    print(write(Path(__file__).resolve().parents[1] / "world"), "PDFs")
