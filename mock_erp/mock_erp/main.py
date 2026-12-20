"""A mock ERP and a Slack-style webhook sink, standing in for the systems an AP team integrates with.

The ERP owns the vendor master, purchase orders, goods receipts, in-transit shipments (ASNs), price
notices and the AP ledger. It loads the synthetic world from ``erp.json`` at startup and keeps changes in
memory (restart = fresh world).

Behaviours worth testing against:

* Two bearer tokens. The read token can call every GET and nothing else; posting an invoice, receiving
  goods or changing a vendor's bank account needs the write token.
* Every write requires an ``Idempotency-Key``. A retried request with the same key returns the original
  result instead of posting twice; the same key with a different body is a 409.
* ``CHAOS_FAILURE_RATE`` makes writes fail with 503 at random, half of them *after* committing (the
  response is lost, the posting isn't), which is exactly the case idempotency keys exist for.
* A bank-account change must name two different approvers and how the change was verified.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import random
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

Record = dict[str, Any]
WORLD = Path(os.environ.get("ERP_WORLD", Path(__file__).resolve().parents[2] / "data/world/erp.json"))
# Public development defaults; compose and Terraform override both. The API refuses to start with them outside dev.
DEV_READ_TOKEN = "dev-erp-read-token"  # noqa: S105
DEV_WRITE_TOKEN = "dev-erp-write-token"  # noqa: S105


class State:
    def __init__(self, data: Record, chaos: float = 0.0, seed: int = 7) -> None:
        self.data = copy.deepcopy(data)
        self.vendors = {v["vendor_id"]: v for v in self.data["vendors"]}
        self.pos = {p["po_number"]: p for p in self.data["purchaseOrders"]}
        self.ap: dict[str, Record] = {}
        self.idem: dict[str, tuple[str, Record]] = {}  # key -> (body hash, response)
        self.slack: list[Record] = []
        self.chaos = chaos
        self.rng = random.Random(seed)
        self.lock = threading.Lock()
        self.counter = 900000


def _hash(body: Record) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class ApInvoiceIn(BaseModel):
    invoice_id: str
    vendor_id: str
    invoice_number: str
    invoice_date: str
    due_date: str | None = None
    total: str
    currency: str = "USD"
    po_number: str | None = None
    gl_lines: list[Record] = Field(default_factory=list)
    approved_by: list[str] = Field(min_length=1)


class BankChangeIn(BaseModel):
    bank_name: str
    bank_account: str
    verified_by: str = Field(min_length=5)  # e.g. "callback to contact on file, 555-0189"
    approved_by: list[str] = Field(min_length=2)
    ticket: str


class ReceiptIn(BaseModel):
    po_number: str
    lines: list[Record]
    asn_id: str | None = None


class SlackMessage(BaseModel):
    text: str
    channel: str | None = None
    blocks: list[Record] | None = None
    event_id: str | None = None


def token(request: Request, authorization: Annotated[str | None, Header()] = None) -> str:
    """Returns "read" or "write" for a valid bearer token."""
    read, write = request.app.state.tokens
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and value:
        if hmac.compare_digest(value, write):
            return "write"
        if hmac.compare_digest(value, read):
            return "read"
    raise HTTPException(401, "Missing or invalid token")


def writer(access: Annotated[str, Depends(token)]) -> str:
    if access != "write":
        raise HTTPException(403, "This token is read-only")
    return access


def create_app(
    data: Record | None = None,
    chaos: float | None = None,
    read_token: str | None = None,
    write_token: str | None = None,
) -> FastAPI:
    read = read_token if read_token is not None else os.environ.get("ERP_READ_TOKEN", DEV_READ_TOKEN)
    write = write_token if write_token is not None else os.environ.get("ERP_WRITE_TOKEN", DEV_WRITE_TOKEN)
    if len(read) < 16 or len(write) < 16 or read == write:
        raise RuntimeError("ERP_READ_TOKEN and ERP_WRITE_TOKEN must be distinct and at least 16 characters")
    world = data if data is not None else json.loads(WORLD.read_text())
    state = State(world, chaos if chaos is not None else float(os.environ.get("CHAOS_FAILURE_RATE", "0")))
    app = FastAPI(
        title="Mock ERP",
        version="1.0.0",
        description="Synthetic ERP (vendor master, POs, receipts, AP ledger) and a Slack-style webhook sink.",
    )
    app.state.erp = state
    app.state.tokens = (read, write)

    def idempotent(key: str | None, body: Record, run: Any) -> JSONResponse:
        if not key:
            raise HTTPException(400, "Idempotency-Key header is required for writes")
        digest = _hash(body)
        with state.lock:
            if key in state.idem:
                seen, response = state.idem[key]
                if seen != digest:
                    raise HTTPException(409, "Idempotency-Key reused with a different request body")
                return JSONResponse({**response, "replayed": True})
            if state.chaos and state.rng.random() < state.chaos / 2:
                return JSONResponse({"detail": "Injected failure before commit"}, status_code=503)
            response = run()
            state.idem[key] = (digest, response)
            if state.chaos and state.rng.random() < state.chaos / 2:
                return JSONResponse({"detail": "Injected failure after commit"}, status_code=503)
        return JSONResponse(response, status_code=201)

    @app.get("/health")
    def health() -> Record:
        return {
            "status": "ok",
            "vendors": len(state.vendors),
            "purchaseOrders": len(state.pos),
            "apInvoices": len(state.ap),
            "chaos": state.chaos,
        }

    @app.get("/erp/vendors", dependencies=[Depends(token)])
    def vendors(tax_id: str | None = None, name: str | None = None) -> list[Record]:
        if tax_id:
            return [v for v in state.vendors.values() if v["tax_id"] == tax_id]
        if name is not None:
            return list(state.vendors.values())  # the caller fuzzy-matches; the master is small
        return list(state.vendors.values())

    @app.get("/erp/vendors/{vendor_id}", dependencies=[Depends(token)])
    def vendor(vendor_id: str) -> Record:
        if vendor_id not in state.vendors:
            raise HTTPException(404, "No such vendor")
        found: Record = state.vendors[vendor_id]
        return found

    @app.get("/erp/vendors/{vendor_id}/bank-history", dependencies=[Depends(token)])
    def bank_history(vendor_id: str) -> list[Record]:
        return [b for b in state.data["bankHistory"] if b["vendor_id"] == vendor_id]

    @app.get("/erp/purchase-orders/{po_number}", dependencies=[Depends(token)])
    def po(po_number: str) -> Record:
        if po_number not in state.pos:
            raise HTTPException(404, "No such purchase order")
        order: Record = state.pos[po_number]
        return order

    @app.get("/erp/purchase-orders/{po_number}/receipts", dependencies=[Depends(token)])
    def receipts(po_number: str) -> list[Record]:
        return [r for r in state.data["receipts"] if r["po_number"] == po_number]

    @app.get("/erp/purchase-orders/{po_number}/asns", dependencies=[Depends(token)])
    def asns(po_number: str) -> list[Record]:
        received = {r.get("asn_id") for r in state.data["receipts"]}
        return [a for a in state.data["asns"] if a["po_number"] == po_number and a["asn_id"] not in received]

    @app.get("/erp/price-notices", dependencies=[Depends(token)])
    def notices(vendor_id: str | None = None) -> list[Record]:
        return [n for n in state.data["priceNotices"] if vendor_id is None or n["vendor_id"] == vendor_id]

    @app.get("/erp/ap-invoices", dependencies=[Depends(token)])
    def ap_invoices(limit: Annotated[int, Query(le=500)] = 100) -> list[Record]:
        return list(state.ap.values())[-limit:]

    @app.post("/erp/ap-invoices", dependencies=[Depends(writer)])
    def post_invoice(body: ApInvoiceIn, idempotency_key: Annotated[str | None, Header()] = None) -> JSONResponse:
        if body.vendor_id not in state.vendors:
            raise HTTPException(422, "Unknown vendor")

        def run() -> Record:
            state.counter += 1
            doc = {
                "erp_document": f"AP-{state.counter}",
                **body.model_dump(),
                "status": "open",
                "payment_scheduled_for": body.due_date,
                "posted_at": datetime.now(UTC).isoformat(),
            }
            state.ap[doc["erp_document"]] = doc
            return {"erp_document": doc["erp_document"], "status": "open", "payment_scheduled_for": body.due_date}

        return idempotent(idempotency_key, body.model_dump(), run)

    @app.post("/erp/vendors/{vendor_id}/bank-account", dependencies=[Depends(writer)])
    def change_bank(
        vendor_id: str, body: BankChangeIn, idempotency_key: Annotated[str | None, Header()] = None
    ) -> JSONResponse:
        v = state.vendors.get(vendor_id)
        if v is None:
            raise HTTPException(404, "No such vendor")
        if len(set(body.approved_by)) < 2:
            raise HTTPException(422, "A bank change needs two different approvers")

        def run() -> Record:
            old = v["bank_account"]
            v["bank_name"], v["bank_account"] = body.bank_name, body.bank_account
            entry = {
                "vendor_id": vendor_id,
                "changed": datetime.now(UTC).date().isoformat(),
                "old_account_last4": old[-4:],
                "new_account_last4": body.bank_account[-4:],
                "verified_by": body.verified_by,
                "approved_by": body.approved_by,
                "ticket": body.ticket,
            }
            state.data["bankHistory"].append(entry)
            return {"vendor_id": vendor_id, "bank_account_last4": body.bank_account[-4:], "status": "changed"}

        return idempotent(idempotency_key, body.model_dump(), run)

    @app.post("/erp/receipts", dependencies=[Depends(writer)])
    def post_receipt(body: ReceiptIn, idempotency_key: Annotated[str | None, Header()] = None) -> JSONResponse:
        if body.po_number not in state.pos:
            raise HTTPException(404, "No such purchase order")

        def run() -> Record:
            rc = {
                "receipt_id": f"GR-{70001 + len(state.data['receipts'])}",
                "po_number": body.po_number,
                "received": datetime.now(UTC).date().isoformat(),
                "lines": body.lines,
                "received_by": "receiving",
                "asn_id": body.asn_id,
            }
            state.data["receipts"].append(rc)
            return rc

        return idempotent(idempotency_key, body.model_dump(), run)

    @app.post("/slack/webhook")
    def slack_in(msg: SlackMessage) -> Record:
        with state.lock:
            if msg.event_id and any(m.get("event_id") == msg.event_id for m in state.slack):
                return {"ok": True, "duplicate": True}
            state.slack.append({**msg.model_dump(), "received_at": datetime.now(UTC).isoformat()})
        return {"ok": True}

    @app.get("/slack/messages")
    def slack_out(limit: Annotated[int, Query(le=500)] = 50) -> list[Record]:
        return list(reversed(state.slack[-limit:]))

    return app


def run() -> None:
    uvicorn.run(create_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "9401")))


if __name__ == "__main__":
    run()
