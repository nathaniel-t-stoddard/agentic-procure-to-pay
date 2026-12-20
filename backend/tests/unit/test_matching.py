from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.domain.models import ExceptionCode, ExtractedLine
from app.domain.policy import DEFAULT_POLICY, Policy
from app.integrations.gateways import LocalErp, MemoryHistory, PriorInvoice
from app.matching.engine import build_context, match
from tests.conftest import as_extracted, first


async def run(x: dict[str, Any], erp: LocalErp, history: MemoryHistory | None = None, **changes: Any) -> Any:
    inv = as_extracted(x, **changes)
    ctx = await build_context(inv, erp, history or MemoryHistory())
    return match(inv, ctx)


@pytest.mark.parametrize(
    "label",
    [
        "clean",
        "price_within_tolerance",
        "partial_receipt_billed_correctly",
        "price_variance_notice",
        "price_variance_overbilled",
        "qty_over_received_in_transit",
        "qty_over_received",
        "unknown_vendor",
        "bank_change",
        "no_po",
        "tax_error",
    ],
)
async def test_each_planted_problem_raises_its_exception(truth: dict[str, Any], erp: LocalErp, label: str) -> None:
    x = first(truth, label)
    result = await run(x, erp)
    assert result.codes == x["expected_exceptions"]


async def test_price_notice_is_found_as_evidence(truth: dict[str, Any], erp: LocalErp) -> None:
    result = await run(first(truth, "price_variance_notice"), erp)
    (line,) = result.exceptions[0].evidence["lines"]
    assert str(line["priceNotice"]).startswith("PN-")


async def test_in_transit_quantity_is_reported(truth: dict[str, Any], erp: LocalErp) -> None:
    result = await run(first(truth, "qty_over_received_in_transit"), erp)
    assert any(lm.in_transit_qty > 0 for lm in result.lines)


async def test_price_tolerance_boundary(truth: dict[str, Any], erp: LocalErp) -> None:
    x = first(truth, "clean")
    po = await erp.get_po(x["po_number"])
    assert po is not None
    pl = po["lines"][0]
    lines = [dict(ln) for ln in x["lines"]]
    idx = next(i for i, ln in enumerate(lines) if ln["po_line"] == pl["line"])
    base = Decimal(pl["unit_price"])

    def billed(price: Decimal) -> dict[str, Any]:
        out = [dict(ln) for ln in lines]
        qty = Decimal(out[idx]["quantity"])
        out[idx].update(unit_price=str(price), amount=str((price * qty).quantize(Decimal("0.01"))))
        sub = sum(Decimal(ln["amount"]) for ln in out)
        return {
            "lines": [
                ExtractedLine(**{k: ln[k] for k in ("description", "sku", "quantity", "unit_price", "amount")})
                for ln in out
            ],
            "subtotal": sub,
            "tax": (sub * DEFAULT_POLICY.tax_rate).quantize(Decimal("0.01")) if Decimal(x["tax"]) else Decimal("0.00"),
        }

    within = (base * Decimal("1.019")).quantize(Decimal("0.01"))
    over = (base * Decimal("1.03")).quantize(Decimal("0.01"))
    small = await run(x, erp, **billed(within))
    big = await run(x, erp, **billed(over))
    assert (
        ExceptionCode.PRICE_VARIANCE.value not in small.codes
        or abs(Decimal(small.exceptions[0].evidence["totalVariance"])) > DEFAULT_POLICY.tolerance.price_abs_per_invoice
    )
    assert ExceptionCode.PRICE_VARIANCE.value in big.codes


async def test_exact_and_reformatted_duplicates(truth: dict[str, Any], erp: LocalErp) -> None:
    for label in ("duplicate_exact", "duplicate_reformatted"):
        dup = first(truth, label, scanned=None)
        orig = truth[dup["duplicate_of"]]
        history = MemoryHistory()
        history.add(
            orig["vendor_id"],
            PriorInvoice(
                orig["invoice_id"],
                orig["invoice_number"],
                date.fromisoformat(orig["invoice_date"]),
                Decimal(orig["total"]),
                orig["po_number"],
                "posted",
            ),
        )
        result = await run(dup, erp, history)
        assert result.codes == ["DUPLICATE"] and result.duplicate_of == orig["invoice_id"]


async def test_rejected_prior_is_not_a_duplicate(truth: dict[str, Any], erp: LocalErp) -> None:
    dup = first(truth, "duplicate_exact", scanned=None)
    orig = truth[dup["duplicate_of"]]
    history = MemoryHistory()
    history.add(
        orig["vendor_id"],
        PriorInvoice(
            orig["invoice_id"],
            orig["invoice_number"],
            date.fromisoformat(orig["invoice_date"]),
            Decimal(orig["total"]),
            orig["po_number"],
            "rejected",
        ),
    )
    assert "DUPLICATE" not in (await run(dup, erp, history)).codes


async def test_cumulative_billing_against_the_same_po(truth: dict[str, Any], erp: LocalErp) -> None:
    x = first(truth, "clean")
    history = MemoryHistory()
    billed = {ln["po_line"]: Decimal(ln["quantity"]) for ln in x["lines"]}
    history.add(
        x["vendor_id"],
        PriorInvoice(
            "INV-X", "OTHER-1", date.fromisoformat(x["invoice_date"]), Decimal("1.00"), x["po_number"], "posted", billed
        ),
    )
    result = await run(x, erp, history)
    assert "QUANTITY_VARIANCE" in result.codes


async def test_po_of_another_vendor(truth: dict[str, Any], erp: LocalErp, erp_data: dict[str, Any]) -> None:
    x = first(truth, "clean")
    other = next(p for p in erp_data["purchaseOrders"] if p["vendor_id"] != x["vendor_id"])
    result = await run(x, erp, po_reference=other["po_number"])
    assert result.codes[0] == "PO_NOT_FOUND"


async def test_vendor_matched_by_name_when_tax_id_missing(truth: dict[str, Any], erp: LocalErp) -> None:
    x = first(truth, "clean")
    result = await run(x, erp, vendor_tax_id=None)
    assert result.vendor_match == "name" and result.vendor_id == x["vendor_id"]


async def test_tax_on_services_is_a_mismatch(truth: dict[str, Any], erp: LocalErp) -> None:
    x = first(truth, "no_po")
    result = await run(x, erp, tax="7.00", total=str(Decimal(x["total"]) + 7))
    assert "TAX_MISMATCH" in result.codes


async def test_inconsistent_arithmetic_is_an_exception(truth: dict[str, Any], erp: LocalErp) -> None:
    inv = as_extracted(first(truth, "clean"))
    ctx = await build_context(inv, erp, MemoryHistory())
    result = match(inv, ctx, extraction_checks={"totals_add_up": False})
    assert "ARITHMETIC" in result.codes


def test_approval_chain_bands() -> None:
    p = Policy()
    assert p.approval_chain(Decimal("900")) == ["ap_manager"]
    assert p.approval_chain(Decimal("10000")) == ["ap_manager"]
    assert p.approval_chain(Decimal("10000.01")) == ["controller"]
    assert p.approval_chain(Decimal("30000")) == ["controller", "cfo"]
    assert p.approval_chain(Decimal("12000"), after_exception=True) == ["controller"]
    assert p.describe()["approvalBands"][-1]["upTo"] is None
