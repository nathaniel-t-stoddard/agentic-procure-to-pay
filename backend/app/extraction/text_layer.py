"""Baseline extractor for digital invoices: read the PDF's text layer, find fields by label, cross-check the math.

It knows invoice vocabulary (the many ways vendors write "Invoice number" or "Amount due") and reads line-item
tables by column, not any one vendor's template. Every field gets a confidence: high when it was found under a
recognized label and parsed cleanly, raised or lowered by arithmetic cross-checks (lines sum to the subtotal,
subtotal + tax + shipping = total, quantity x price = amount). A scanned invoice has no text layer, so this
returns nothing and the vision extractor (or a person) takes over.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError
from pypdf import PdfReader

from app.domain.models import CENT, ExtractedInvoice, ExtractedLine, Extraction

LABELS: dict[str, list[str]] = {
    "invoice_number": [
        "invoice #",
        "invoice no.",
        "invoice number",
        "invoice no",
        "bill number",
        "document",
        "inv #",
        "invoice",
    ],
    "invoice_date": ["invoice date", "issued", "bill date", "date"],
    "due_date": ["due date", "payment due", "pay by", "terms due", "due"],
    "payment_terms": ["terms"],
    "po_reference": ["po number", "purchase order", "your order", "cust po", "order ref.", "p.o.", "po #", "po"],
}
TOTAL_ROWS = {
    "subtotal": ["subtotal", "sub-total", "net amount"],
    "tax": ["sales tax", "tax", "vat"],
    "shipping": ["shipping", "freight", "delivery"],
}
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%d.%m.%Y", "%B %d, %Y", "%b %d, %Y", "%d-%b-%Y", "%d %B %Y"]
MONEY = re.compile(r"^\$?-?[\d,]+\.\d{2}$")
SKU = re.compile(r"^[A-Z]{2,5}-\d{3,5}-\d{2}$")
TAX_ID = re.compile(r"\bTax ID[:\s]+(\d{2}-\d{7})\b", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
ACCOUNT = re.compile(r"\bAccount(?: no\.?| number)?[:\s]+([A-Z0-9-]{6,34})\b", re.I)


def page_text(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)


def has_text_layer(pdf: bytes) -> bool:
    return len(re.sub(r"\s", "", page_text(pdf))) > 40


def parse_date(raw: str) -> date | None:
    raw = raw.strip().rstrip(".")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def parse_money(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace("$", "").replace(",", "")).quantize(CENT)
    except InvalidOperation:
        return None


def cells(line: str) -> list[str]:
    return [c for c in re.split(r"\s{2,}", line.strip()) if c]


def find_label(lines: list[str], names: list[str]) -> tuple[str | None, float]:
    """The value printed after ``Label:``; earlier names in the list are more specific and win."""
    for rank, name in enumerate(names):
        pattern = re.compile(r"(?:^|\s{2,})" + re.escape(name) + r"\s*:\s+(\S.*?)\s*$", re.I)
        for line in lines:
            m = pattern.search(line)
            if m:
                return m.group(1), 0.97 if rank < len(names) - 1 else 0.9
    return None, 0.0


def parse_table(lines: list[str]) -> tuple[list[ExtractedLine], int]:
    """Line items: the rows under a header that names Description and Amount, until the first blank gap."""
    start = next(
        (
            i
            for i, ln in enumerate(lines)
            if re.search(r"\bdescription\b", ln, re.I) and re.search(r"\bamount\b", ln, re.I)
        ),
        None,
    )
    if start is None:
        return [], 0
    out: list[ExtractedLine] = []
    bad = 0
    for line in lines[start + 1 :]:
        if not line.strip():
            if out:
                break
            continue
        parts = cells(line)
        # a quantity printed tight against the description ("200 Corrugated box") splits on one space
        if parts and re.match(r"^\d+\s+\D", parts[0]) and not MONEY.match(parts[0]):
            q, rest = parts[0].split(None, 1)
            parts = [q, rest, *parts[1:]]
        nums = [p for p in parts if re.fullmatch(r"\$?[\d,]+(?:\.\d+)?", p)]
        sku = next((p for p in parts if SKU.match(p)), None)
        desc = " ".join(p for p in parts if p not in nums and p != sku)
        if len(nums) < 3 or not desc:
            bad += 1
            continue
        qty, price, amount = (Decimal(n.replace(",", "").replace("$", "")) for n in nums[-3:])
        out.append(
            ExtractedLine(description=desc, sku=sku, quantity=qty, unit_price=price, amount=amount.quantize(CENT))
        )
    return out, bad


def parse_totals(lines: list[str]) -> tuple[dict[str, Decimal], float]:
    found: dict[str, Decimal] = {}
    conf = 0.95
    for line in lines:
        parts = cells(line)
        if len(parts) < 2 or not MONEY.match(parts[-1]):
            continue
        label = parts[-2].lower().rstrip(":")
        value = parse_money(parts[-1])
        if value is None:
            continue
        for key, names in TOTAL_ROWS.items():
            if label in names and key not in found:
                found[key] = value
                break
        else:
            if parts[-1].startswith("$"):
                found["total"] = value  # the bold, dollar-signed row is the amount due
    if "total" not in found:
        conf = 0.6
    return found, conf


def extract(pdf: bytes) -> Extraction:
    text = page_text(pdf)
    if len(re.sub(r"\s", "", text)) <= 40:
        return Extraction(method="text_layer", warnings=["No text layer: the document is an image (scanned)."])
    lines = text.splitlines()
    nonblank = [ln for ln in lines if ln.strip()]
    conf: dict[str, float] = {}
    warnings: list[str] = []

    vendor_name = cells(nonblank[0])[0] if nonblank else ""
    conf["vendor_name"] = 0.9 if vendor_name else 0.0
    address = [cells(ln)[0] for ln in nonblank[1:3] if cells(ln)]
    tax_m = TAX_ID.search(text)
    conf["vendor_tax_id"] = 0.98 if tax_m else 0.0
    email_m = EMAIL.search(text)

    fields: dict[str, str | None] = {}
    for key, names in LABELS.items():
        fields[key], conf[key] = find_label(lines, names)
    # some layouts print the PO next to the bill-to block without a right-hand label
    if fields["po_reference"] is None:
        m = re.search(r"(?:purchase order|po number|p\.o\.)\s*:\s*(\S+)", text, re.I)
        if m:
            fields["po_reference"], conf["po_reference"] = m.group(1), 0.9
        else:
            conf["po_reference"] = 0.9  # absence is itself a finding (a non-PO invoice)

    inv_date = parse_date(fields["invoice_date"] or "")
    due = parse_date(fields["due_date"] or "")
    if fields["invoice_date"] and not inv_date:
        conf["invoice_date"] = 0.3
        warnings.append(f"Unreadable invoice date {fields['invoice_date']!r}")
    if fields["due_date"] and not due:
        conf["due_date"] = 0.3

    items, bad_rows = parse_table(lines)
    conf["lines"] = 0.95 if items and not bad_rows else (0.6 if items else 0.0)
    if bad_rows:
        warnings.append(f"{bad_rows} line-item row(s) could not be read")
    totals, total_conf = parse_totals(lines)
    for key in ("subtotal", "tax", "shipping", "total"):
        conf[key] = total_conf if key in totals or key == "shipping" else 0.5

    remit_bank = None
    for i, ln in enumerate(nonblank):
        if re.match(r"^\s*(remit payment to|remit to|remittance)\b", ln, re.I) and i + 1 < len(nonblank):
            remit_bank = cells(nonblank[i + 1])[0]
            break
    acct_m = ACCOUNT.search(text)
    conf["remit_account"] = 0.97 if acct_m else 0.0
    notes = ""
    if acct_m:
        after = text[acct_m.end() :].strip()
        notes = re.sub(r"\s+", " ", after)

    # Arithmetic cross-checks raise or lower confidence in the amounts.
    checks: dict[str, bool] = {}
    subtotal = totals.get("subtotal")
    tax = totals.get("tax", Decimal("0.00"))
    shipping = totals.get("shipping", Decimal("0.00"))
    total = totals.get("total")
    if items:
        checks["line_amounts"] = all(abs(ln.quantity * ln.unit_price - ln.amount) <= Decimal("0.01") for ln in items)
        if subtotal is not None:
            checks["lines_sum_to_subtotal"] = sum((ln.amount for ln in items), Decimal(0)) == subtotal
    if subtotal is not None and total is not None:
        checks["totals_add_up"] = subtotal + tax + shipping == total
    for name, ok in checks.items():
        targets = {
            "line_amounts": ["lines"],
            "lines_sum_to_subtotal": ["lines", "subtotal"],
            "totals_add_up": ["subtotal", "tax", "shipping", "total"],
        }[name]
        for t in targets:
            conf[t] = min(0.99, conf.get(t, 0) + 0.03) if ok else min(conf.get(t, 0), 0.55)
        if not ok:
            warnings.append(f"Cross-check failed: {name.replace('_', ' ')}")

    try:
        invoice = ExtractedInvoice(
            vendor_name=vendor_name,
            vendor_tax_id=tax_m.group(1) if tax_m else None,
            vendor_email=email_m.group(0) if email_m else None,
            vendor_address=address,
            invoice_number=fields["invoice_number"] or "",
            invoice_date=inv_date or date.min,
            due_date=due,
            payment_terms=fields["payment_terms"],
            po_reference=fields["po_reference"],
            lines=items,
            subtotal=subtotal if subtotal is not None else Decimal(0),
            tax=tax,
            shipping=shipping,
            total=total if total is not None else Decimal(0),
            remit_bank_name=remit_bank,
            remit_account=acct_m.group(1) if acct_m else None,
            notes=notes,
        )
    except ValidationError as exc:
        return Extraction(method="text_layer", confidence=conf, warnings=[*warnings, f"Validation failed: {exc}"])
    if not invoice.invoice_number:
        conf["invoice_number"] = 0.0
    if inv_date is None:
        conf["invoice_date"] = 0.0
    key_fields = ["vendor_name", "invoice_number", "invoice_date", "lines", "subtotal", "total", "remit_account"]
    overall = min(conf.get(k, 0.0) for k in key_fields)
    return Extraction(
        method="text_layer",
        invoice=invoice,
        confidence=conf,
        overall=round(overall, 3),
        checks=checks,
        warnings=warnings,
    )
