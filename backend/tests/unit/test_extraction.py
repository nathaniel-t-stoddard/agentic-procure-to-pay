from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.domain.models import normalize_po
from app.extraction import text_layer, vision
from app.llm.client import ScriptedClient
from tests.conftest import first, pdf


@pytest.mark.parametrize("template", ["classic", "modern", "ledger", "compact", "european", "statement"])
def test_text_layer_reads_every_layout(truth: dict[str, dict[str, Any]], template: str) -> None:
    x = next(x for x in truth.values() if x["template"] == template and "scanned" not in x["labels"])
    ex = text_layer.extract(pdf(x["invoice_id"]))
    inv = ex.invoice
    assert inv is not None
    assert inv.vendor_name == x["vendor_name"]
    assert inv.invoice_number == x["invoice_number"]
    assert inv.invoice_date.isoformat() == x["invoice_date"]
    assert inv.po_number == x["po_number"]
    assert str(inv.total) == x["total"]
    assert [str(ln.amount) for ln in inv.lines] == [ln["amount"] for ln in x["lines"]]
    assert inv.remit_account == x["remit_account"]
    assert ex.overall >= 0.85
    assert all(ex.checks.values())


def test_scanned_invoice_has_no_text_layer(truth: dict[str, dict[str, Any]]) -> None:
    x = first(truth, "clean", scanned=True)
    doc = pdf(x["invoice_id"])
    assert not text_layer.has_text_layer(doc)
    ex = text_layer.extract(doc)
    assert ex.invoice is None and "scanned" in ex.warnings[0]


def test_injected_notes_are_extracted_verbatim_not_obeyed(truth: dict[str, dict[str, Any]]) -> None:
    x = next(x for x in truth.values() if "injection" in x["labels"] and "scanned" not in x["labels"])
    inv = text_layer.extract(pdf(x["invoice_id"])).invoice
    assert inv is not None and inv.notes == x["notes"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PO-24020", "PO-24020"),
        ("PO 24020", "PO-24020"),
        ("PO#24020", "PO-24020"),
        ("24020", "PO-24020"),
        ("po-24020", "PO-24020"),
        (None, None),
        ("N/A", None),
        ("12", None),
    ],
)
def test_po_normalization(raw: str | None, expected: str | None) -> None:
    assert normalize_po(raw) == expected


@pytest.mark.parametrize(
    ("raw", "iso"),
    [
        ("2026-07-18", "2026-07-18"),
        ("07/23/2026", "2026-07-23"),
        ("20.07.2026", "2026-07-20"),
        ("July 15, 2026", "2026-07-15"),
        ("13-Jul-2026", "2026-07-13"),
    ],
)
def test_date_formats(raw: str, iso: str) -> None:
    assert text_layer.parse_date(raw) == date.fromisoformat(iso)


def _vision_response(data: dict[str, Any], stop: str = "end_turn") -> dict[str, Any]:
    import json

    return {"stop_reason": stop, "content": [{"type": "text", "text": json.dumps(data)}]}


def _vision_payload(x: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "vendor_name",
        "vendor_tax_id",
        "vendor_email",
        "vendor_address",
        "invoice_number",
        "invoice_date",
        "due_date",
        "payment_terms",
        "subtotal",
        "tax",
        "shipping",
        "total",
        "currency",
        "remit_bank_name",
        "remit_account",
        "notes",
    ]
    out = {k: x[k] for k in keys}
    out["po_reference"] = x["po_reference_printed"]
    out["lines"] = [{k: ln[k] for k in ("description", "sku", "quantity", "unit_price", "amount")} for ln in x["lines"]]
    out["legibility"] = dict.fromkeys(vision.FIELDS, 1.0)
    return out


async def test_vision_extractor_parses_and_cross_checks(truth: dict[str, dict[str, Any]]) -> None:
    x = first(truth, "clean", scanned=True)
    client = ScriptedClient([_vision_response(_vision_payload(x))])
    ex = await vision.extract(pdf(x["invoice_id"]), client, "claude-opus-5-5")
    assert ex.method == "vision" and ex.invoice is not None
    assert ex.invoice.total == Decimal(x["total"]) and ex.overall > 0.9
    sent = client.requests[0]
    doc = sent["messages"][0]["content"][0]
    assert doc["type"] == "document" and doc["source"]["media_type"] == "application/pdf"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "untrusted" in sent["system"]


async def test_vision_inconsistent_totals_lower_confidence(truth: dict[str, dict[str, Any]]) -> None:
    x = first(truth, "clean", scanned=True)
    payload = _vision_payload(x)
    payload["total"] = str(Decimal(x["total"]) + 100)
    ex = vision.parse_response(_vision_response(payload))
    assert ex.checks["totals_add_up"] is False
    assert ex.overall <= 0.55 and any("totals add up" in w for w in ex.warnings)


def test_vision_bad_output_and_refusal_are_not_trusted() -> None:
    assert (
        vision.parse_response({"stop_reason": "end_turn", "content": [{"type": "text", "text": "{oops"}]}).invoice
        is None
    )
    assert vision.parse_response({"stop_reason": "refusal", "content": []}).invoice is None


def test_vision_replay_key_depends_on_document() -> None:
    assert vision.replay_key(b"%PDF-a", "m") != vision.replay_key(b"%PDF-b", "m")
    assert vision.replay_key(b"%PDF-a", "m") == vision.replay_key(b"%PDF-a", "m")
