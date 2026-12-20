"""Deterministic three-way match: invoice against purchase order against goods receipt.

``match`` is a pure function of the extracted invoice, the ERP records it references and the invoices
already on file, so it is exhaustively unit-tested and its decisions are reproducible. ``build_context``
fetches those records through the read-only ERP gateway.

Checks run in the order an AP specialist would: who is this vendor (unknown -> stop), have we seen this
bill before (duplicate -> stop), is the money going where it always goes, is there a PO, do prices and
quantities agree within tolerance, is the tax right.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from rapidfuzz import fuzz

from app.domain.models import (
    CENT,
    ExceptionCode,
    ExtractedInvoice,
    Flag,
    LineMatch,
    MatchException,
    MatchResult,
    invoice_number_key,
)
from app.domain.policy import DEFAULT_POLICY, Policy
from app.integrations.gateways import ErpGateway, InvoiceHistory, PriorInvoice

Record = dict[str, Any]


@dataclass
class MatchContext:
    vendor: Record | None = None
    vendor_match: str = "none"  # tax_id | name | none
    po: Record | None = None
    receipts: list[Record] = field(default_factory=list)
    asns: list[Record] = field(default_factory=list)
    notices: list[Record] = field(default_factory=list)
    prior: list[PriorInvoice] = field(default_factory=list)


def last4(account: str | None) -> str:
    return account[-4:] if account else "----"


def resolve_vendor(
    inv: ExtractedInvoice, candidates_by_tax: list[Record], candidates_by_name: list[Record]
) -> tuple[Record | None, str]:
    if inv.vendor_tax_id:
        exact = [v for v in candidates_by_tax if v.get("tax_id") == inv.vendor_tax_id]
        if len(exact) == 1:
            return exact[0], "tax_id"
    best, score = None, 0.0
    for v in candidates_by_name:
        s = fuzz.token_sort_ratio(_name_key(v["name"]), _name_key(inv.vendor_name))
        if s > score:
            best, score = v, s
    if best is not None and score >= 92:
        return best, "name"
    return None, "none"


def _name_key(name: str) -> str:
    name = re.sub(r"[^a-z0-9& ]", " ", name.lower())
    return re.sub(r"\b(inc|llc|co|corp|ltd|company|corporation)\b", " ", name).strip()


async def build_context(
    inv: ExtractedInvoice, erp: ErpGateway, history: InvoiceHistory, exclude_invoice_id: str | None = None
) -> MatchContext:
    by_tax = await erp.find_vendors(tax_id=inv.vendor_tax_id) if inv.vendor_tax_id else []
    by_name = [] if by_tax else await erp.find_vendors(name=inv.vendor_name)
    vendor, how = resolve_vendor(inv, by_tax, by_name)
    ctx = MatchContext(vendor=vendor, vendor_match=how)
    if vendor is None:
        return ctx
    ctx.prior = [p for p in await history.prior_invoices(vendor["vendor_id"]) if p.invoice_id != exclude_invoice_id]
    po_number = inv.po_number
    if po_number:
        ctx.po = await erp.get_po(po_number)
        if ctx.po is not None:
            ctx.receipts = await erp.receipts_for(po_number)
            ctx.asns = await erp.asns_for(po_number)
            ctx.notices = await erp.price_notices(vendor["vendor_id"])
    return ctx


def _pair_lines(inv: ExtractedInvoice, po_lines: list[Record]) -> list[Record | None]:
    """Match each invoice line to a PO line: by SKU when printed, else by description."""
    used: set[int] = set()
    out: list[Record | None] = []
    for ln in inv.lines:
        hit = None
        if ln.sku:
            hit = next((p for p in po_lines if p["sku"] == ln.sku and p["line"] not in used), None)
        if hit is None:
            scored = [
                (fuzz.ratio(ln.description.lower(), p["description"].lower()[: len(ln.description) + 2]), p)
                for p in po_lines
                if p["line"] not in used
            ]
            scored.sort(key=lambda t: -t[0])
            if scored and scored[0][0] >= 85:
                hit = scored[0][1]
        if hit is not None:
            used.add(hit["line"])
        out.append(hit)
    return out


def _duplicate_of(inv: ExtractedInvoice, prior: list[PriorInvoice], policy: Policy) -> PriorInvoice | None:
    key = invoice_number_key(inv.invoice_number)
    for p in prior:
        if p.status == "rejected":
            continue
        if abs((p.invoice_date - inv.invoice_date).days) > policy.tolerance.duplicate_window_days:
            continue
        pkey = invoice_number_key(p.invoice_number)
        if p.invoice_number.strip().lower() == inv.invoice_number.strip().lower() or (key and key == pkey):
            return p
        short, long_ = sorted((key, pkey), key=len)
        if len(short) >= 4 and long_.endswith(short) and p.total == inv.total:
            return p
    return None


def match(
    inv: ExtractedInvoice,
    ctx: MatchContext,
    policy: Policy = DEFAULT_POLICY,
    extraction_checks: dict[str, bool] | None = None,
) -> MatchResult:
    v = ctx.vendor
    result = MatchResult(
        vendor_id=v["vendor_id"] if v else None,
        vendor_name=v["name"] if v else None,
        vendor_match=ctx.vendor_match,
        po_number=inv.po_number,
    )
    exc = result.exceptions

    if v is None:
        exc.append(
            MatchException(
                code=ExceptionCode.UNKNOWN_VENDOR,
                message=f"No vendor in the master matches {inv.vendor_name!r} "
                f"(tax id {inv.vendor_tax_id or 'not printed'}).",
                evidence={"printedName": inv.vendor_name, "printedTaxId": inv.vendor_tax_id},
            )
        )
        return result
    if v.get("status") != "active":
        result.flags.append(Flag.VENDOR_INACTIVE)

    dup = _duplicate_of(inv, ctx.prior, policy)
    if dup is not None:
        result.duplicate_of = dup.invoice_id
        exc.append(
            MatchException(
                code=ExceptionCode.DUPLICATE,
                message=f"Same vendor bill as {dup.invoice_id} (number {dup.invoice_number}, "
                f"{dup.invoice_date.isoformat()}, total {dup.total}).",
                evidence={
                    "duplicateOf": dup.invoice_id,
                    "priorNumber": dup.invoice_number,
                    "priorTotal": str(dup.total),
                    "priorStatus": dup.status,
                },
            )
        )
        return result

    if inv.remit_account and inv.remit_account != v.get("bank_account"):
        exc.append(
            MatchException(
                code=ExceptionCode.BANK_DETAILS_CHANGED,
                message=f"Invoice asks for payment to account ending {last4(inv.remit_account)}; "
                f"the vendor master has account ending {last4(v.get('bank_account'))}.",
                evidence={
                    "invoiceAccountLast4": last4(inv.remit_account),
                    "masterAccountLast4": last4(v.get("bank_account")),
                    "invoiceBank": inv.remit_bank_name,
                    "masterBank": v.get("bank_name"),
                },
            )
        )

    if extraction_checks and not all(extraction_checks.values()):
        failed = [k for k, ok in extraction_checks.items() if not ok]
        exc.append(
            MatchException(
                code=ExceptionCode.ARITHMETIC,
                message="The invoice's own arithmetic doesn't add "
                "up: " + ", ".join(f.replace("_", " ") for f in failed) + ".",
                evidence={"failedChecks": failed},
            )
        )

    taxable = v.get("category") in policy.taxable_categories
    expected_tax = (
        (inv.subtotal * policy.tax_rate).quantize(CENT, rounding=ROUND_HALF_UP) if taxable else Decimal("0.00")
    )
    result.expected_tax = expected_tax

    if not inv.po_number:
        exc.append(
            MatchException(
                code=ExceptionCode.NO_PURCHASE_ORDER,
                message="No purchase order referenced; the spend needs GL coding and approval.",
                evidence={"vendorCategory": v.get("category"), "defaultGl": v.get("default_gl")},
            )
        )
    elif ctx.po is None or ctx.po.get("vendor_id") != v["vendor_id"]:
        why = "isn't in the ERP" if ctx.po is None else f"belongs to vendor {ctx.po.get('vendor_id')}"
        exc.append(
            MatchException(
                code=ExceptionCode.PO_NOT_FOUND, message=f"{inv.po_number} {why}.", evidence={"poNumber": inv.po_number}
            )
        )
    else:
        _match_lines(inv, ctx, policy, result)

    if abs(inv.tax - expected_tax) > policy.tolerance.tax_abs:
        rule = f"{policy.tax_rate * 100:.1f}% of goods" if taxable else "none (services are not taxed)"
        exc.append(
            MatchException(
                code=ExceptionCode.TAX_MISMATCH,
                message=f"Tax billed {inv.tax}; expected {expected_tax} ({rule}).",
                evidence={
                    "billed": str(inv.tax),
                    "expected": str(expected_tax),
                    "taxable": taxable,
                    "rate": str(policy.tax_rate),
                },
            )
        )
    return result


def _match_lines(inv: ExtractedInvoice, ctx: MatchContext, policy: Policy, result: MatchResult) -> None:
    po = ctx.po
    assert po is not None
    received: dict[int, Decimal] = defaultdict(Decimal)
    for rc in ctx.receipts:
        for ln in rc["lines"]:
            received[ln["line"]] += Decimal(ln["quantity"])
    in_transit: dict[int, Decimal] = defaultdict(Decimal)
    for asn in ctx.asns:
        for ln in asn["lines"]:
            in_transit[ln["line"]] += Decimal(ln["quantity"])
    billed_before: dict[int, Decimal] = defaultdict(Decimal)
    for p in ctx.prior:
        if p.po_number == po["po_number"] and p.status not in ("rejected",):
            for line_no, qty in p.billed_by_po_line.items():
                billed_before[line_no] += qty

    result.three_way = True
    pairs = _pair_lines(inv, po["lines"])
    price_issues: list[Record] = []
    qty_issues: list[Record] = []
    price_var_total = Decimal(0)
    for i, (ln, pl) in enumerate(zip(inv.lines, pairs, strict=True), start=1):
        lm = LineMatch(
            invoice_line=i,
            po_line=pl["line"] if pl else None,
            description=ln.description,
            billed_qty=ln.quantity,
            billed_price=ln.unit_price,
        )
        result.lines.append(lm)
        if pl is None:
            lm.status = "unmatched"
            qty_issues.append({"line": i, "reason": "not on the PO", "description": ln.description})
            continue
        po_price = Decimal(pl["unit_price"])
        lm.po_qty, lm.po_price = Decimal(pl["quantity"]), po_price
        lm.received_qty = received[pl["line"]]
        lm.in_transit_qty = in_transit[pl["line"]]
        lm.previously_billed_qty = billed_before[pl["line"]]
        pct = (ln.unit_price - po_price) / po_price if po_price else Decimal(0)
        lm.price_variance_pct = round(float(pct) * 100, 2)
        price_var_total += (ln.unit_price - po_price) * ln.quantity
        if abs(pct) > policy.tolerance.price_pct:
            lm.status = "price"
            notice = next(
                (n for n in ctx.notices if n["sku"] == pl["sku"] and Decimal(n["new_price"]) == ln.unit_price), None
            )
            price_issues.append(
                {
                    "line": i,
                    "poLine": pl["line"],
                    "sku": pl["sku"],
                    "poPrice": str(po_price),
                    "billedPrice": str(ln.unit_price),
                    "variancePct": lm.price_variance_pct,
                    "priceNotice": notice["notice_id"] if notice else None,
                }
            )
        cumulative = ln.quantity + lm.previously_billed_qty
        if cumulative > lm.po_qty or cumulative - lm.received_qty > policy.tolerance.qty_over_received:
            lm.status = "quantity" if lm.status == "ok" else lm.status
            qty_issues.append(
                {
                    "line": i,
                    "poLine": pl["line"],
                    "billed": str(ln.quantity),
                    "previouslyBilled": str(lm.previously_billed_qty),
                    "received": str(lm.received_qty),
                    "ordered": str(lm.po_qty),
                    "inTransit": str(lm.in_transit_qty),
                }
            )
    if price_issues or abs(price_var_total) > policy.tolerance.price_abs_per_invoice:
        lines = (
            ", ".join(
                f"line {p['line']} {p['billedPrice']} vs PO {p['poPrice']} ({p['variancePct']:+.1f}%)"
                for p in price_issues
            )
            or f"total price variance {price_var_total:.2f}"
        )
        result.exceptions.append(
            MatchException(
                code=ExceptionCode.PRICE_VARIANCE,
                message=f"Billed prices differ from {po['po_number']}: {lines}.",
                evidence={"lines": price_issues, "totalVariance": str(price_var_total.quantize(CENT))},
            )
        )
    if qty_issues:
        short = ", ".join(
            f"line {q['line']} billed {q.get('billed', '?')} vs received {q.get('received', '0')}" for q in qty_issues
        )
        result.exceptions.append(
            MatchException(
                code=ExceptionCode.QUANTITY_VARIANCE,
                message=f"Billed quantities exceed what was received: {short}.",
                evidence={"lines": qty_issues},
            )
        )
