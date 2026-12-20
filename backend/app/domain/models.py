"""The invoice as extracted, the result of matching it, and the vocabulary of exceptions and resolutions."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CENT = Decimal("0.01")


class ExceptionCode(StrEnum):
    UNKNOWN_VENDOR = "UNKNOWN_VENDOR"
    DUPLICATE = "DUPLICATE"
    BANK_DETAILS_CHANGED = "BANK_DETAILS_CHANGED"
    NO_PURCHASE_ORDER = "NO_PURCHASE_ORDER"
    PO_NOT_FOUND = "PO_NOT_FOUND"
    PRICE_VARIANCE = "PRICE_VARIANCE"
    QUANTITY_VARIANCE = "QUANTITY_VARIANCE"
    TAX_MISMATCH = "TAX_MISMATCH"
    ARITHMETIC = "ARITHMETIC"


class Flag(StrEnum):
    """Not match failures, but reasons a human must look before money moves."""

    SUSPICIOUS_INSTRUCTIONS = "SUSPICIOUS_INSTRUCTIONS"  # the document addresses automated systems
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    VENDOR_INACTIVE = "VENDOR_INACTIVE"


class Resolution(StrEnum):
    APPROVE = "approve"
    ROUTE_TO_BUYER = "route_to_buyer"
    REQUEST_CREDIT_MEMO = "request_credit_memo"
    HOLD_FOR_RECEIPT = "hold_for_receipt"
    REJECT_DUPLICATE = "reject_duplicate"
    ROUTE_TO_VENDOR_ONBOARDING = "route_to_vendor_onboarding"
    HOLD_FOR_VENDOR_VERIFICATION = "hold_for_vendor_verification"
    ROUTE_FOR_CODING_APPROVAL = "route_for_coding_approval"
    REQUEST_CORRECTED_INVOICE = "request_corrected_invoice"


RESOLUTION_HELP: dict[Resolution, str] = {
    Resolution.APPROVE: "The variance is explained and acceptable; send the invoice to the approval chain.",
    Resolution.ROUTE_TO_BUYER: "Ask the PO's buyer to confirm a price change and amend the PO.",
    Resolution.REQUEST_CREDIT_MEMO: "The vendor over-billed; ask for a credit memo and hold the invoice.",
    Resolution.HOLD_FOR_RECEIPT: "Goods are in transit; hold until the receipt posts, then match again.",
    Resolution.REJECT_DUPLICATE: "The invoice was already received; reject it and tell the vendor.",
    Resolution.ROUTE_TO_VENDOR_ONBOARDING: "The vendor isn't in the master; send to procurement for onboarding.",
    Resolution.HOLD_FOR_VENDOR_VERIFICATION: (
        "Remittance details differ from the vendor master; hold and verify by calling the contact on file."
    ),
    Resolution.ROUTE_FOR_CODING_APPROVAL: "No PO; propose GL coding and send to the cost-center approver.",
    Resolution.REQUEST_CORRECTED_INVOICE: "The vendor's tax or arithmetic is wrong; ask for a corrected invoice.",
}


def normalize_po(raw: str | None) -> str | None:
    """'PO 24020', 'PO#24020', '24020', 'po-24020' -> 'PO-24020'."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    return f"PO-{digits}" if 4 <= len(digits) <= 8 else None


def invoice_number_key(raw: str) -> str:
    """Comparable form of an invoice number: digits only, without leading zeros."""
    return re.sub(r"\D", "", raw).lstrip("0")


class Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class ExtractedLine(Model):
    description: str
    sku: str | None = None
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


class ExtractedInvoice(Model):
    vendor_name: str
    vendor_tax_id: str | None = None
    vendor_email: str | None = None
    vendor_address: list[str] = Field(default_factory=list)
    invoice_number: str
    invoice_date: date
    due_date: date | None = None
    payment_terms: str | None = None
    po_reference: str | None = None  # as printed
    lines: list[ExtractedLine] = Field(min_length=1)
    subtotal: Decimal
    tax: Decimal = Decimal("0.00")
    shipping: Decimal = Decimal("0.00")
    total: Decimal
    currency: str = "USD"
    remit_bank_name: str | None = None
    remit_account: str | None = None
    notes: str = ""

    @field_validator("subtotal", "tax", "shipping", "total")
    @classmethod
    def _cents(cls, v: Decimal) -> Decimal:
        return v.quantize(CENT)

    @property
    def po_number(self) -> str | None:
        return normalize_po(self.po_reference)


ExtractionMethod = Literal["text_layer", "vision", "manual"]


class Extraction(Model):
    method: ExtractionMethod
    invoice: ExtractedInvoice | None = None
    confidence: dict[str, float] = Field(default_factory=dict)  # per field, 0..1
    overall: float = 0.0
    checks: dict[str, bool] = Field(default_factory=dict)  # arithmetic cross-checks
    warnings: list[str] = Field(default_factory=list)


class LineMatch(Model):
    invoice_line: int
    po_line: int | None
    description: str
    billed_qty: Decimal
    billed_price: Decimal
    po_qty: Decimal | None = None
    po_price: Decimal | None = None
    received_qty: Decimal | None = None
    in_transit_qty: Decimal = Decimal(0)
    previously_billed_qty: Decimal = Decimal(0)
    price_variance_pct: float | None = None
    status: Literal["ok", "price", "quantity", "unmatched"] = "ok"


class MatchException(Model):
    code: ExceptionCode
    message: str
    evidence: dict[str, object] = Field(default_factory=dict)


class MatchResult(Model):
    vendor_id: str | None
    vendor_name: str | None
    vendor_match: Literal["tax_id", "name", "none"]
    po_number: str | None
    lines: list[LineMatch] = Field(default_factory=list)
    exceptions: list[MatchException] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    duplicate_of: str | None = None
    expected_tax: Decimal | None = None
    three_way: bool = False  # PO and receipt both checked

    @property
    def codes(self) -> list[str]:
        return [e.code.value for e in self.exceptions]
