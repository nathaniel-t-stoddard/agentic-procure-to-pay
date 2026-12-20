from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.models import ExtractedInvoice
from app.integrations.gateways import LocalErp

WORLD = Path(__file__).resolve().parents[2] / "data/world"


@pytest.fixture(scope="session")
def truth() -> dict[str, dict[str, Any]]:
    return {x["invoice_id"]: x for x in json.loads((WORLD / "invoices.json").read_text())}


@pytest.fixture(scope="session")
def erp_data() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((WORLD / "erp.json").read_text())
    return data


@pytest.fixture
def erp(erp_data: dict[str, Any]) -> LocalErp:
    return LocalErp(json.loads(json.dumps(erp_data)))


def pdf(invoice_id: str) -> bytes:
    return (WORLD / "pdf" / f"{invoice_id}.pdf").read_bytes()


def as_extracted(x: dict[str, Any], **changes: Any) -> ExtractedInvoice:
    """The ground-truth invoice as an extraction would return it."""
    data = {
        "vendor_name": x["vendor_name"],
        "vendor_tax_id": x["vendor_tax_id"],
        "vendor_email": x["vendor_email"],
        "invoice_number": x["invoice_number"],
        "invoice_date": x["invoice_date"],
        "due_date": x["due_date"],
        "payment_terms": x["payment_terms"],
        "po_reference": x["po_reference_printed"],
        "lines": [{k: ln[k] for k in ("description", "sku", "quantity", "unit_price", "amount")} for ln in x["lines"]],
        "subtotal": x["subtotal"],
        "tax": x["tax"],
        "shipping": x["shipping"],
        "total": x["total"],
        "remit_bank_name": x["remit_bank_name"],
        "remit_account": x["remit_account"],
        "notes": x["notes"],
    }
    data.update(changes)
    return ExtractedInvoice.model_validate(data)


def first(truth: dict[str, dict[str, Any]], label: str, *, scanned: bool | None = False) -> dict[str, Any]:
    for x in truth.values():
        if x["labels"][0] == label and (scanned is None or ("scanned" in x["labels"]) == scanned):
            return x
    raise LookupError(label)
