"""What the worker does for each job kind. Each step is safe to run again after a crash or a retry."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import text

from app.agent.guard import suspicious_instructions
from app.agent.runner import run_agent
from app.agent.tools import AgentContext
from app.core.config import Settings
from app.core.metrics import AGENT_RUNS, INVOICES_ROUTED, STEP_SECONDS
from app.db.session import audit, transaction
from app.domain.models import ExtractedInvoice, Extraction, Flag
from app.domain.policy import Policy
from app.extraction import text_layer, vision
from app.integrations.gateways import ErpError, ErpGateway, ErpWriter
from app.llm.client import LLMClient, LLMError
from app.matching.engine import build_context, match
from app.workflow.queue import Job, enqueue, notify
from app.workflow.service import Conflict, DbHistory, load, route_after_match, transition

log = structlog.get_logger("steps")


class Deferred(Exception):
    """Run this job again later without counting an attempt."""

    def __init__(self, seconds: float, why: str) -> None:
        super().__init__(why)
        self.seconds = seconds


class StepError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Deps:
    settings: Settings
    policy: Policy
    erp: ErpGateway
    writer: ErpWriter | None
    llm: LLMClient


def _json(extraction: Extraction) -> dict[str, Any]:
    data: dict[str, Any] = extraction.model_dump(mode="json")
    return data


async def step_extract(job: Job, deps: Deps) -> None:
    async with transaction() as conn:
        inv = await load(conn, str(job.invoice_id), lock=True)
        if inv.status not in ("received", "extracting"):
            return  # already past this step (a retried job)
        doc = (
            await conn.execute(text("SELECT content, has_text FROM documents WHERE id = :id"), {"id": inv.document_id})
        ).one()
        await transition(conn, inv.id, "extracting", "system:extractor", "extraction.started")
    pdf = bytes(doc.content)
    extraction = (
        await asyncio.to_thread(text_layer.extract, pdf)
        if doc.has_text
        else Extraction(method="text_layer", warnings=["No text layer: the document is an image (scanned)."])
    )
    if extraction.invoice is None:
        key = vision.replay_key(pdf, deps.settings.llm_model)
        if deps.llm.has_recording(key):
            try:
                extraction = await vision.extract(pdf, deps.llm, deps.settings.llm_model)
            except LLMError as exc:
                extraction.warnings.append(f"Vision extraction failed: {exc}")
        else:
            extraction.warnings.append(
                "Vision extraction is off (replay mode with no recording for this "
                "document); a person enters the fields."
            )
    async with transaction() as conn:
        fields = _header_fields(extraction)
        if extraction.invoice is None or extraction.overall < deps.settings.extraction_min_confidence:
            await transition(
                conn,
                inv.id,
                "needs_entry",
                "system:extractor",
                "extraction.needs_entry",
                {"method": extraction.method, "confidence": extraction.overall, "warnings": extraction.warnings},
                extraction=_json(extraction),
                extraction_method=extraction.method,
                confidence=extraction.overall,
                flags=[Flag.LOW_CONFIDENCE.value],
                **fields,
            )
            why = extraction.warnings[0] if extraction.warnings else f"confidence {extraction.overall:.2f}"
            await notify(conn, "slack", inv.id, {"channel": "#ap-team", "text": f"{inv.id} needs manual entry: {why}"})
            return
        await transition(
            conn,
            inv.id,
            "matching",
            "system:extractor",
            "extraction.completed",
            {"method": extraction.method, "confidence": extraction.overall},
            extraction=_json(extraction),
            extraction_method=extraction.method,
            confidence=extraction.overall,
            **fields,
        )
        await enqueue(conn, "match", inv.id, f"match:{inv.id}:v1")


def _header_fields(extraction: Extraction) -> dict[str, Any]:
    i = extraction.invoice
    if i is None:
        return {}
    return {
        "vendor_name": i.vendor_name,
        "invoice_number": i.invoice_number,
        "invoice_date": i.invoice_date,
        "due_date": i.due_date,
        "total": i.total,
        "currency": i.currency,
        "po_number": i.po_number,
    }


async def step_match(job: Job, deps: Deps) -> None:
    async with transaction() as conn:
        inv = await load(conn, str(job.invoice_id))
        if inv.status != "matching":
            return
        # Ordering barrier: duplicates and cumulative PO billing depend on arrival order, so an invoice is
        # matched only after everything that arrived before it has been read (manual-entry ones excepted).
        earlier = (
            await conn.execute(
                text("SELECT count(*) FROM invoices WHERE received_at < :at AND status IN ('received', 'extracting')"),
                {"at": inv.received_at},
            )
        ).scalar_one()
        if earlier:
            raise Deferred(0.5, f"{earlier} earlier invoice(s) still being read")
        extraction = Extraction.model_validate(inv.extraction)
        assert extraction.invoice is not None
        ctx = await build_context(
            extraction.invoice, deps.erp, DbHistory(conn, before=inv.received_at), exclude_invoice_id=inv.id
        )
    result = match(extraction.invoice, ctx, deps.policy, extraction.checks)
    if suspicious_instructions(extraction.invoice.notes, *(ln.description for ln in extraction.invoice.lines)):
        result.flags.append(Flag.SUSPICIOUS_INSTRUCTIONS)
    async with transaction() as conn:
        try:
            outcome = await route_after_match(
                conn,
                inv.id,
                result,
                Decimal(extraction.invoice.total),
                deps.policy,
                attempt_key=str(inv.version),
                had_exception=inv.resolution is not None,
            )
        except Conflict:
            return  # someone else moved it meanwhile
    INVOICES_ROUTED.labels(outcome).inc()


async def step_agent(job: Job, deps: Deps) -> None:
    async with transaction() as conn:
        inv = await load(conn, str(job.invoice_id))
        if inv.status != "exception":
            return
        done = (
            await conn.execute(
                text(
                    "SELECT 1 FROM agent_runs WHERE invoice_id = :id AND started_at > "
                    "(SELECT max(at) FROM audit_log WHERE invoice_id = :id AND action = "
                    "'match.exceptions')"
                ),
                {"id": inv.id},
            )
        ).first()
        if done:
            return
        extraction = Extraction.model_validate(inv.extraction)
        from app.domain.models import MatchResult

        result = MatchResult.model_validate(inv.match)
        history_rows = (
            await DbHistory(conn, before=inv.received_at).prior_invoices(inv.vendor_id) if inv.vendor_id else []
        )
    po = await deps.erp.get_po(result.po_number) if result.po_number else None
    history = _StaticHistory(history_rows)
    assert extraction.invoice is not None
    ctx = AgentContext(
        inv.id, extraction.invoice, result, deps.erp, history, deps.policy, buyer=po.get("buyer") if po else None
    )
    client = deps.llm if deps.settings.agent_mode == "auto" else None
    outcome = await run_agent(ctx, client, deps.settings.llm_model, max_turns=deps.settings.agent_max_turns)
    AGENT_RUNS.labels(outcome.mode, str(outcome.guard.get("overridden", False)).lower()).inc()
    async with transaction() as conn:
        proposal = {**(outcome.proposal or {}), "drafts": outcome.drafts, "coding": outcome.coding}
        await conn.execute(
            text("""INSERT INTO agent_runs (invoice_id, mode, status, resolution, proposal, trace, guard, usage,
                                            finished_at)
                    VALUES (:id, :mode, :status, :res, CAST(:proposal AS jsonb), CAST(:trace AS jsonb),
                            CAST(:guard AS jsonb), CAST(:usage AS jsonb), now())"""),
            {
                "id": inv.id,
                "mode": outcome.mode,
                "status": "proposed" if outcome.proposal else "no_proposal",
                "res": (outcome.proposal or {}).get("resolution"),
                "proposal": json.dumps(proposal, default=str),
                "trace": json.dumps(outcome.trace, default=str),
                "guard": json.dumps(outcome.guard, default=str),
                "usage": json.dumps({**outcome.usage, "note": outcome.note}, default=str),
            },
        )
        await audit(
            conn,
            f"agent:{outcome.mode}",
            "agent.proposed",
            inv.id,
            {
                "resolution": (outcome.proposal or {}).get("resolution"),
                "guard": outcome.guard,
                "tools": [t["name"] for t in outcome.trace if t.get("type") == "tool"],
            },
        )
        await notify(
            conn,
            "slack",
            inv.id,
            {
                "channel": "#ap-team",
                "text": f"{inv.id} ({inv.vendor_name}): {', '.join(inv.exceptions)}. Suggested: "
                f"{(outcome.proposal or {}).get('resolution', 'none')}. Needs a decision.",
            },
        )


class _StaticHistory:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    async def prior_invoices(self, vendor_id: str) -> list[Any]:
        return list(self.rows)


def _erp(exc: ErpError) -> StepError:
    return StepError(str(exc), retryable=exc.retryable)


async def step_post(job: Job, deps: Deps) -> None:
    assert deps.writer is not None, "posting needs the ERP write token"
    async with transaction() as conn:
        inv = await load(conn, str(job.invoice_id), lock=True)
        if inv.status in ("posted",):
            return
        if inv.status == "approved":
            await transition(conn, inv.id, "posting", "system:poster", "posting.started")
        elif inv.status not in ("posting", "failed"):
            return
        approvers = [
            r.decided_by
            for r in await conn.execute(
                text(
                    "SELECT decided_by FROM approvals WHERE invoice_id = :id AND kind IN ('payment', 'coding') "
                    "AND status = 'approved' ORDER BY step"
                ),
                {"id": inv.id},
            )
        ] or ["system:stp"]
    coding = (inv.match or {}).get("coding") or []
    body = {
        "invoice_id": inv.id,
        "vendor_id": inv.vendor_id,
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat(),
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
        "total": str(inv.total),
        "currency": inv.currency,
        "po_number": inv.po_number,
        "gl_lines": coding,
        "approved_by": approvers,
    }
    try:
        # One key per invoice: however many times this step runs, the ERP books the invoice once.
        posted = await deps.writer.post_invoice(body, idempotency_key=f"ap-invoice:{inv.id}")
    except ErpError as exc:
        if not exc.retryable:
            async with transaction() as conn:
                await transition(conn, inv.id, "failed", "system:poster", "posting.failed", {"error": str(exc)})
        raise _erp(exc) from exc
    async with transaction() as conn:
        await transition(
            conn,
            inv.id,
            "posted",
            "system:poster",
            "invoice.posted",
            {"erpDocument": posted["erp_document"], "replayed": posted.get("replayed", False)},
            erp_document=posted["erp_document"],
            posted_at=datetime.now(UTC),
        )
        if not inv.straight_through:
            await notify(
                conn,
                "slack",
                inv.id,
                {
                    "channel": "#ap-team",
                    "text": f"{inv.id} posted to the ERP as {posted['erp_document']}; payment scheduled for "
                    f"{posted.get('payment_scheduled_for')}.",
                },
            )


async def step_bank_change(job: Job, deps: Deps) -> None:
    assert deps.writer is not None
    async with transaction() as conn:
        inv = await load(conn, str(job.invoice_id))
    extraction = ExtractedInvoice.model_validate((inv.extraction or {}).get("invoice"))
    if not inv.vendor_id or not extraction.remit_account:
        raise StepError("No vendor or remittance account to change", retryable=False)
    body = {
        "bank_name": extraction.remit_bank_name or "unknown",
        "bank_account": extraction.remit_account,
        "verified_by": job.payload.get("verification") or "callback to contact on file",
        "approved_by": job.payload.get("approvedBy", []),
        "ticket": f"{inv.id}-bank",
    }
    try:
        await deps.writer.change_bank_account(inv.vendor_id, body, idempotency_key=job.idempotency_key)
    except ErpError as exc:
        raise _erp(exc) from exc
    async with transaction() as conn:
        await audit(
            conn,
            "system:erp",
            "vendor.bank_changed",
            inv.id,
            {
                "vendor": inv.vendor_id,
                "newAccountLast4": extraction.remit_account[-4:],
                "approvedBy": body["approved_by"],
            },
        )
        from app.workflow.service import request_rematch

        await request_rematch(conn, "system:erp", inv.id, "vendor bank details updated after verification")


async def step_receive(job: Job, deps: Deps) -> None:
    """Demo helper: the dock receives an in-transit shipment, then the invoice is matched again."""
    assert deps.writer is not None
    po = job.payload["po_number"]
    for asn in await deps.erp.asns_for(po):
        try:
            await deps.writer.post_receipt(
                {"po_number": po, "lines": asn["lines"], "asn_id": asn["asn_id"]},
                idempotency_key=f"receipt:{asn['asn_id']}",
            )
        except ErpError as exc:
            raise _erp(exc) from exc
    async with transaction() as conn:
        await audit(conn, "system:erp", "receipt.posted", job.invoice_id, {"po": po})
        from app.workflow.service import request_rematch

        await request_rematch(conn, "system:erp", str(job.invoice_id), "in-transit goods received")


STEPS = {
    "extract": step_extract,
    "match": step_match,
    "agent": step_agent,
    "post": step_post,
    "bank_change": step_bank_change,
    "receive": step_receive,
}


async def run_step(job: Job, deps: Deps) -> None:
    with STEP_SECONDS.labels(job.kind).time():
        await STEPS[job.kind](job, deps)
