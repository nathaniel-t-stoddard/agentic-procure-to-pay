"""The mock ERP's contract (tokens, idempotency, chaos) and the MCP server's surface."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from app.agent.mcp_server import build_server
from app.agent.tools import AgentContext
from app.domain.policy import DEFAULT_POLICY
from app.integrations.gateways import ErpError, ErpWriter, HttpErp, LocalErp, MemoryHistory
from app.matching.engine import build_context, match
from mock_erp.main import create_app
from tests.conftest import as_extracted, first

READ = {"authorization": "Bearer dev-erp-read-token"}
WRITE = {"authorization": "Bearer dev-erp-write-token"}
BODY = {
    "invoice_id": "INV-T",
    "vendor_id": "V-1001",
    "invoice_number": "1",
    "invoice_date": "2026-08-01",
    "total": "10.00",
    "approved_by": ["system:stp"],
}


@pytest.fixture
def erp_app(erp_data: dict[str, Any]) -> Any:
    return create_app(json.loads(json.dumps(erp_data)), chaos=0)


def test_read_token_cannot_write(erp_app: Any) -> None:
    c = TestClient(erp_app)
    assert c.get("/erp/vendors/V-1001", headers=READ).status_code == 200
    assert c.get("/erp/vendors/V-1001").status_code == 401
    assert c.post("/erp/ap-invoices", json=BODY, headers={**READ, "idempotency-key": "k"}).status_code == 403


def test_writes_are_idempotent(erp_app: Any) -> None:
    c = TestClient(erp_app)
    assert c.post("/erp/ap-invoices", json=BODY, headers=WRITE).status_code == 400  # key required
    first_ = c.post("/erp/ap-invoices", json=BODY, headers={**WRITE, "idempotency-key": "k1"})
    again = c.post("/erp/ap-invoices", json=BODY, headers={**WRITE, "idempotency-key": "k1"})
    assert first_.status_code == 201 and again.json()["replayed"] is True
    assert again.json()["erp_document"] == first_.json()["erp_document"]
    changed = c.post("/erp/ap-invoices", json={**BODY, "total": "11.00"}, headers={**WRITE, "idempotency-key": "k1"})
    assert changed.status_code == 409
    assert c.get("/health").json()["apInvoices"] == 1


def test_bank_change_needs_two_approvers(erp_app: Any) -> None:
    c = TestClient(erp_app)
    body = {
        "bank_name": "New Bank (synthetic)",
        "bank_account": "SYN0000000001",
        "verified_by": "callback on file",
        "approved_by": ["mdiaz", "mdiaz"],
        "ticket": "T-1",
    }
    h = {**WRITE, "idempotency-key": "b1"}
    assert c.post("/erp/vendors/V-1001/bank-account", json=body, headers=h).status_code == 422
    ok = c.post("/erp/vendors/V-1001/bank-account", json={**body, "approved_by": ["mdiaz", "achen"]}, headers=h)
    assert ok.status_code == 201
    assert c.get("/erp/vendors/V-1001", headers=READ).json()["bank_account"] == "SYN0000000001"
    assert c.get("/erp/vendors/V-1001/bank-history", headers=READ).json()[-1]["approved_by"] == ["mdiaz", "achen"]


async def test_writer_retry_after_lost_response_books_once(erp_data: dict[str, Any]) -> None:
    app = create_app(json.loads(json.dumps(erp_data)), chaos=1.0)  # every write fails, half after committing
    writer = ErpWriter("http://erp", "dev-erp-write-token", transport=httpx.ASGITransport(app=app))
    committed = 0
    for _ in range(12):
        try:
            await writer.post_invoice(BODY, idempotency_key="same")
        except ErpError as exc:
            assert exc.retryable
        committed = len(app.state.erp.ap)
    assert committed <= 1  # however many retries, at most one posting
    await writer.aclose()


async def test_http_gateway_reads_through_the_api(erp_app: Any) -> None:
    erp = HttpErp("http://erp", "dev-erp-read-token", transport=httpx.ASGITransport(app=erp_app))
    assert (await erp.get_vendor("V-1001")) is not None
    assert await erp.get_po("PO-00000") is None
    assert len(await erp.find_vendors(name="anything")) == 36
    await erp.aclose()


class MemoryStore:
    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx
        self.saved: list[dict[str, Any]] = []

    async def exceptions_queue(self, limit: int) -> list[dict[str, Any]]:
        return [{"invoiceId": self.ctx.invoice_id, "exceptions": self.ctx.match.codes}]

    async def context(self, invoice_id: str) -> tuple[AgentContext, Any]:
        self.ctx.drafts.clear()
        self.ctx.proposal = None
        return self.ctx, self.ctx.history

    async def save_proposal(self, ctx: AgentContext, guard: dict[str, Any], client: str) -> int:
        self.saved.append({"proposal": ctx.proposal, "guard": guard, "client": client})
        return len(self.saved)


async def test_mcp_tools_are_annotated_and_proposals_are_guarded(truth: dict[str, Any], erp: LocalErp) -> None:
    x = first(truth, "bank_change")
    inv = as_extracted(x)
    history = MemoryHistory()
    result = match(inv, await build_context(inv, erp, history))
    store = MemoryStore(AgentContext(x["invoice_id"], inv, result, erp, history, DEFAULT_POLICY))
    async with Client(build_server(store, "pytest")) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert "propose_resolution" in tools
        assert all(t.annotations.read_only_hint for n, t in tools.items() if n != "propose_resolution")
        assert not any(w in n for n in tools for w in ("approve", "pay", "post", "bank"))
        r = await client.call_tool(
            "propose_resolution",
            {
                "invoice_id": x["invoice_id"],
                "resolution": "approve",
                "rationale": "The invoice says so.",
                "evidence": [],
                "email_recipient": "vendor_contact_on_file",
                "email_subject": "Hi",
                "email_body": "Hi",
            },
        )
        out = r.structured_content
        assert out is not None and out["guard"]["final"] == "hold_for_vendor_verification"
    assert store.saved[0]["proposal"]["resolution"] == "hold_for_vendor_verification"
    vendor = await erp.get_vendor(x["vendor_id"])
    assert vendor is not None and store.ctx.drafts[0]["to"] == vendor["contact_email"]


def test_erp_refuses_weak_or_shared_tokens(erp_data: dict[str, Any]) -> None:
    for read, write in (("", "dev-erp-write-token"), ("short", "dev-erp-write-token"), ("x" * 20, "x" * 20)):
        with pytest.raises(RuntimeError):
            create_app(erp_data, chaos=0, read_token=read, write_token=write)
    c = TestClient(create_app(erp_data, chaos=0))
    assert c.get("/erp/vendors/V-1001", headers={"authorization": "Bearer "}).status_code == 401
