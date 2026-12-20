"""HTTP API: the invoice board, review and decisions, approvals, audit, dashboard and ops."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Header, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.guard import allowed_resolutions
from app.agent.tools import CHART_OF_ACCOUNTS, COST_CENTERS
from app.core.config import get_settings
from app.core.security import PERSONAS, CurrentUser, User, issue_token, require
from app.db.session import audit, transaction
from app.domain.models import RESOLUTION_HELP, ExceptionCode, ExtractedInvoice, Extraction, Resolution
from app.domain.policy import policy_for
from app.seed import add_document
from app.workflow.queue import enqueue
from app.workflow.service import (
    Conflict,
    EmailDraft,
    Forbidden,
    approve_step,
    load,
    request_rematch,
    resolve_exception,
    transition,
)

auth = APIRouter(prefix="/api/auth", tags=["auth"])
api = APIRouter(prefix="/api", tags=["invoices"])
ops = APIRouter(prefix="/api/ops", tags=["ops"])

BOARD_COLUMNS = [
    ("inbox", ["received", "extracting", "matching"]),
    ("needs_entry", ["needs_entry"]),
    ("exception", ["exception"]),
    ("pending_approval", ["pending_approval"]),
    ("on_hold", ["on_hold"]),
    ("approved", ["approved", "posting"]),
    ("posted", ["posted"]),
    ("rejected", ["rejected", "failed"]),
]


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, Forbidden):
        return HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    if isinstance(exc, Conflict):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    raise exc


# --------------------------------------------------------------------------- auth
class TokenRequest(BaseModel):
    username: str


class Persona(BaseModel):
    username: str
    displayName: str
    title: str
    roles: list[str]


class TokenResponse(BaseModel):
    accessToken: str
    user: Persona


def _persona(u: User) -> Persona:
    return Persona(username=u.username, displayName=u.display_name, title=u.title, roles=list(u.roles))


@auth.get("/personas", response_model=list[Persona])
async def personas() -> list[Persona]:
    return [_persona(u) for u in PERSONAS.values()]


@auth.post("/token", response_model=TokenResponse)
async def token(body: TokenRequest) -> TokenResponse:
    settings = get_settings()
    if settings.auth_mode != "demo":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo sign-in is disabled")
    user = PERSONAS.get(body.username)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown persona")
    return TokenResponse(accessToken=issue_token(user, settings), user=_persona(user))


@auth.get("/me", response_model=Persona)
async def me(user: CurrentUser) -> Persona:
    return _persona(user)


# --------------------------------------------------------------------------- invoices
def _summary(r: Any) -> dict[str, Any]:
    return {
        "id": r.id,
        "status": r.status,
        "vendorId": r.vendor_id,
        "vendorName": r.vendor_name,
        "invoiceNumber": r.invoice_number,
        "invoiceDate": r.invoice_date,
        "total": str(r.total) if r.total else None,
        "currency": r.currency,
        "poNumber": r.po_number,
        "exceptions": list(r.exceptions),
        "flags": list(r.flags),
        "confidence": r.confidence,
        "extractionMethod": r.extraction_method,
        "resolution": r.resolution,
        "holdReason": r.hold_reason,
        "straightThrough": r.straight_through,
        "receivedOn": r.received_on,
        "receivedAt": r.received_at,
        "updatedAt": r.updated_at,
        "postedAt": r.posted_at,
        "erpDocument": r.erp_document,
        "agentResolution": getattr(r, "agent_resolution", None),
        "pendingRole": getattr(r, "pending_role", None),
    }


SUMMARY_SQL = """
SELECT i.*, ar.resolution AS agent_resolution, ap.required_role AS pending_role
FROM invoices i
LEFT JOIN LATERAL (SELECT resolution FROM agent_runs WHERE invoice_id = i.id ORDER BY id DESC LIMIT 1) ar ON true
LEFT JOIN LATERAL (SELECT required_role FROM approvals WHERE invoice_id = i.id AND status = 'pending'
                   ORDER BY step LIMIT 1) ap ON true
"""


@api.get("/invoices")
async def list_invoices(
    user: CurrentUser,
    status_: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> dict[str, Any]:
    where, params = ["true"], {"limit": limit}
    if status_:
        where.append("i.status = ANY(:statuses)")
        params["statuses"] = status_.split(",")  # type: ignore[assignment]
    if q:
        where.append("(i.id ILIKE :q OR i.vendor_name ILIKE :q OR i.invoice_number ILIKE :q OR i.po_number ILIKE :q)")
        params["q"] = f"%{q}%"  # type: ignore[assignment]
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text(SUMMARY_SQL + " WHERE " + " AND ".join(where) + " ORDER BY i.received_at DESC LIMIT :limit"),
                params,
            )
        ).all()
    items = [_summary(r) for r in rows]
    columns = [
        {"key": key, "statuses": statuses, "count": sum(1 for i in items if i["status"] in statuses)}
        for key, statuses in BOARD_COLUMNS
    ]
    return {"items": items, "columns": columns}


@api.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str, user: CurrentUser) -> dict[str, Any]:
    async with transaction() as conn:
        row = (await conn.execute(text(SUMMARY_SQL + " WHERE i.id = :id"), {"id": invoice_id})).first()
        if row is None:
            raise HTTPException(404, "No such invoice")
        runs = (
            await conn.execute(
                text("SELECT * FROM agent_runs WHERE invoice_id = :id ORDER BY id DESC LIMIT 5"), {"id": invoice_id}
            )
        ).all()
        approvals = (
            await conn.execute(text("SELECT * FROM approvals WHERE invoice_id = :id ORDER BY step"), {"id": invoice_id})
        ).all()
        events = (
            await conn.execute(
                text("SELECT id, at, actor, action, details FROM audit_log WHERE invoice_id = :id ORDER BY id"),
                {"id": invoice_id},
            )
        ).all()
        jobs = (
            await conn.execute(
                text(
                    "SELECT id, kind, status, attempts, max_attempts, last_error, run_after, "
                    "finished_at FROM jobs WHERE invoice_id = :id ORDER BY id"
                ),
                {"id": invoice_id},
            )
        ).all()
        outbox = (
            await conn.execute(
                text(
                    "SELECT id, topic, payload, status, attempts, created_at, sent_at "
                    "FROM outbox WHERE invoice_id = :id ORDER BY id"
                ),
                {"id": invoice_id},
            )
        ).all()
        doc = (
            await conn.execute(
                text("SELECT filename, size_bytes, has_text, sha256 FROM documents WHERE id = :id"),
                {"id": row.document_id},
            )
        ).one()
    codes = [ExceptionCode(c) for c in row.exceptions]
    allowed = sorted(r.value for r in allowed_resolutions(codes)) if codes else []
    return {
        **_summary(row),
        "dueDate": row.due_date,
        "document": {
            "filename": doc.filename,
            "sizeBytes": doc.size_bytes,
            "hasText": doc.has_text,
            "sha256": doc.sha256,
        },
        "extraction": row.extraction,
        "match": row.match,
        "agentRuns": [
            {
                "id": r.id,
                "mode": r.mode,
                "status": r.status,
                "resolution": r.resolution,
                "proposal": r.proposal,
                "trace": r.trace,
                "guard": r.guard,
                "usage": r.usage,
                "startedAt": r.started_at,
                "finishedAt": r.finished_at,
            }
            for r in runs
        ],
        "approvals": [_approval(a) for a in approvals],
        "events": [
            {"id": e.id, "at": e.at, "actor": e.actor, "action": e.action, "details": e.details} for e in events
        ],
        "jobs": [dict(j._mapping) for j in jobs],
        "outbox": [dict(o._mapping) for o in outbox],
        "allowedResolutions": [{"value": r, "help": RESOLUTION_HELP[Resolution(r)]} for r in allowed],
        "version": row.version,
    }


@api.get("/invoices/{invoice_id}/document")
async def get_document(invoice_id: str, user: CurrentUser) -> Response:
    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT d.content, d.filename FROM documents d JOIN invoices i "
                    "ON i.document_id = d.id WHERE i.id = :id"
                ),
                {"id": invoice_id},
            )
        ).first()
    if row is None:
        raise HTTPException(404, "No such invoice")
    return Response(
        bytes(row.content),
        media_type="application/pdf",
        headers={"content-disposition": f'inline; filename="{row.filename}"', "cache-control": "private, max-age=3600"},
    )


@api.post("/invoices", status_code=201)
async def upload_invoice(user: CurrentUser, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    settings = get_settings()
    require(user, "ap_clerk", "ap_manager")
    if not settings.uploads_enabled:
        raise HTTPException(403, "Uploads are turned off on this deployment")
    pdf = await file.read(settings.max_upload_bytes + 1)
    if len(pdf) > settings.max_upload_bytes:
        raise HTTPException(413, "File too large")
    if not pdf.startswith(b"%PDF-"):
        raise HTTPException(415, "Upload a PDF")
    invoice_id = "UP-" + hashlib.sha256(pdf).hexdigest()[:8].upper()
    name = re.sub(r"[^\w.\- ]", "_", file.filename or "invoice.pdf")[:120]
    async with transaction() as conn:
        added = await add_document(conn, pdf, name, invoice_id, date.today(), f"upload:{user.username}")
    if not added:
        raise HTTPException(409, "This exact document was already received")
    return {"id": invoice_id, "status": "received"}


async def _idempotent(conn: AsyncConnection, key: str | None, user: User, body: dict[str, Any]) -> Any:
    """Return the stored response for a repeated Idempotency-Key, or None to proceed."""
    if not key:
        return None
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    row = (
        await conn.execute(text("SELECT actor, request_hash, response FROM api_idempotency WHERE key = :k"), {"k": key})
    ).first()
    if row is None:
        return None
    if row.actor != user.username or row.request_hash != digest:
        raise HTTPException(409, "Idempotency-Key reused with a different request")
    return row.response


async def _remember(conn: AsyncConnection, key: str | None, user: User, body: dict[str, Any], response: Any) -> None:
    if key:
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        await conn.execute(
            text(
                "INSERT INTO api_idempotency (key, actor, request_hash, response) VALUES "
                "(:k, :a, :h, CAST(:r AS jsonb)) ON CONFLICT (key) DO NOTHING"
            ),
            {"k": key, "a": user.username, "h": digest, "r": json.dumps(response, default=str)},
        )


class EmailIn(BaseModel):
    to: str = Field(max_length=200)
    subject: str = Field(max_length=200)
    body: str = Field(max_length=6000)


class CodingLine(BaseModel):
    gl_account: str
    cost_center: str
    amount: Decimal
    memo: str = ""


class ResolveIn(BaseModel):
    resolution: Resolution
    comment: str | None = Field(default=None, max_length=2000)
    email: EmailIn | None = None
    coding: list[CodingLine] | None = None


@api.post("/invoices/{invoice_id}/resolve")
async def resolve(
    invoice_id: str, body: ResolveIn, user: CurrentUser, idempotency_key: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    payload = {"path": f"resolve/{invoice_id}", **body.model_dump(mode="json")}
    coding = None
    if body.coding:
        for ln in body.coding:
            if ln.gl_account not in CHART_OF_ACCOUNTS or ln.cost_center not in COST_CENTERS:
                raise HTTPException(422, f"Unknown GL account or cost center: {ln.gl_account} / {ln.cost_center}")
        coding = [ln.model_dump(mode="json") for ln in body.coding]
    async with transaction() as conn:
        if (seen := await _idempotent(conn, idempotency_key, user, payload)) is not None:
            return dict(seen)
        if body.email is not None:
            inv = await load(conn, invoice_id)
            allowed_to = await _allowed_recipients(conn, inv)
            if body.email.to not in allowed_to:
                raise HTTPException(
                    422,
                    f"Email can go only to {', '.join(sorted(allowed_to))} (the vendor contact on "
                    "file or internal teams), never to an address printed on the invoice",
                )
        try:
            out = await resolve_exception(
                conn,
                user,
                invoice_id,
                body.resolution,
                policy_for(get_settings().stp_limit),
                body.comment,
                EmailDraft(body.email.to, body.email.subject, body.email.body) if body.email else None,
                coding,
            )
        except (Forbidden, Conflict, LookupError) as exc:
            raise _http(exc) from exc
        await _remember(conn, idempotency_key, user, payload, out)
    return out


async def _allowed_recipients(conn: AsyncConnection, inv: Any) -> set[str]:
    allowed = {"procurement@larkspur.example"}
    run = (
        await conn.execute(
            text("SELECT proposal FROM agent_runs WHERE invoice_id = :id ORDER BY id DESC LIMIT 1"), {"id": inv.id}
        )
    ).first()
    for draft in ((run.proposal or {}).get("drafts") or []) if run else []:
        if draft.get("recipient") in ("vendor_contact_on_file", "buyer", "procurement"):
            allowed.add(draft["to"])
    return allowed


class EntryIn(BaseModel):
    invoice: dict[str, Any]


@api.post("/invoices/{invoice_id}/entry")
async def manual_entry(invoice_id: str, body: EntryIn, user: CurrentUser) -> dict[str, Any]:
    require(user, "ap_clerk", "ap_manager")
    try:
        invoice = ExtractedInvoice.model_validate(body.invoice)
    except ValidationError as exc:
        raise HTTPException(422, [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]) from exc
    extraction = Extraction(
        method="manual",
        invoice=invoice,
        overall=1.0,
        confidence=dict.fromkeys(
            ("vendor_name", "invoice_number", "invoice_date", "lines", "subtotal", "total", "remit_account"), 1.0
        ),
        checks={"totals_add_up": invoice.subtotal + invoice.tax + invoice.shipping == invoice.total},
    )
    async with transaction() as conn:
        try:
            out = await transition(
                conn,
                invoice_id,
                "matching",
                user.username,
                "extraction.manual_entry",
                {"fields": ["all"]},
                extraction=extraction.model_dump(mode="json"),
                extraction_method="manual",
                confidence=1.0,
                flags=[],
                vendor_name=invoice.vendor_name,
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                total=invoice.total,
                po_number=invoice.po_number,
            )
        except Conflict as exc:
            raise _http(exc) from exc
        await enqueue(conn, "match", invoice_id, f"match:{invoice_id}:v{out['version']}")
    return out


@api.post("/invoices/{invoice_id}/rematch")
async def rematch(invoice_id: str, user: CurrentUser) -> dict[str, Any]:
    require(user, "ap_clerk", "ap_manager")
    async with transaction() as conn:
        try:
            return await request_rematch(conn, user.username, invoice_id, "requested by AP")
        except (Conflict, LookupError) as exc:
            raise _http(exc) from exc


@api.post("/invoices/{invoice_id}/receive-shipment")
async def receive_shipment(invoice_id: str, user: CurrentUser) -> dict[str, Any]:
    """Demo: tell the dock the in-transit goods arrived (posts the receipt in the ERP, then re-matches)."""
    require(user, "ap_clerk", "ap_manager", "buyer")
    async with transaction() as conn:
        inv = await load(conn, invoice_id)
        if inv.status != "on_hold" or not inv.po_number:
            raise HTTPException(409, "Only a held invoice with a PO can wait for a receipt")
        await enqueue(conn, "receive", invoice_id, f"receive:{invoice_id}:v{inv.version}", {"po_number": inv.po_number})
        await audit(conn, user.username, "receipt.requested", invoice_id, {"po": inv.po_number})
    return {"queued": True}


# --------------------------------------------------------------------------- approvals
def _approval(a: Any) -> dict[str, Any]:
    return {
        "id": a.id,
        "invoiceId": a.invoice_id,
        "kind": a.kind,
        "step": a.step,
        "requiredRole": a.required_role,
        "status": a.status,
        "decidedBy": a.decided_by,
        "decidedAt": a.decided_at,
        "comment": a.comment,
        "createdAt": a.created_at,
    }


@api.get("/approvals")
async def my_approvals(user: CurrentUser, all_: Annotated[bool, Query(alias="all")] = False) -> list[dict[str, Any]]:
    """Pending steps the user can act on now: their role, earlier steps done."""
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text("""
            SELECT a.*, i.vendor_name, i.total, i.invoice_number, i.exceptions, i.flags, i.status AS invoice_status,
                   i.resolution, i.hold_reason
            FROM approvals a JOIN invoices i ON i.id = a.invoice_id
            WHERE a.status = 'pending' AND (:all OR a.required_role = ANY(:roles))
              AND NOT EXISTS (SELECT 1 FROM approvals b WHERE b.invoice_id = a.invoice_id AND b.kind = a.kind
                              AND b.step < a.step AND b.status = 'pending')
            ORDER BY a.created_at"""),
                {"all": all_, "roles": list(user.roles)},
            )
        ).all()
    return [
        {
            **_approval(r),
            "vendorName": r.vendor_name,
            "total": str(r.total),
            "invoiceNumber": r.invoice_number,
            "exceptions": list(r.exceptions),
            "flags": list(r.flags),
            "invoiceStatus": r.invoice_status,
            "resolution": r.resolution,
            "holdReason": r.hold_reason,
        }
        for r in rows
    ]


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=2000)
    verification: str | None = Field(default=None, max_length=500)


@api.post("/approvals/{approval_id}")
async def decide(
    approval_id: int, body: DecisionIn, user: CurrentUser, idempotency_key: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    payload = {"path": f"approvals/{approval_id}", **body.model_dump()}
    async with transaction() as conn:
        if (seen := await _idempotent(conn, idempotency_key, user, payload)) is not None:
            return dict(seen)
        try:
            out = await approve_step(
                conn,
                user,
                approval_id,
                body.decision == "approve",
                policy_for(get_settings().stp_limit),
                body.comment,
                body.verification,
            )
        except (Forbidden, Conflict, LookupError) as exc:
            raise _http(exc) from exc
        await _remember(conn, idempotency_key, user, payload, out)
    return out


# --------------------------------------------------------------------------- audit, policy, dashboard
@api.get("/audit")
async def audit_log(
    user: CurrentUser,
    invoice_id: str | None = None,
    actor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    before: int | None = None,
) -> list[dict[str, Any]]:
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text("""
            SELECT id, at, actor, action, invoice_id, details, hash FROM audit_log
            WHERE (CAST(:inv AS text) IS NULL OR invoice_id = :inv)
              AND (CAST(:actor AS text) IS NULL OR actor = :actor)
              AND (CAST(:before AS bigint) IS NULL OR id < :before)
            ORDER BY id DESC LIMIT :limit"""),
                {"inv": invoice_id, "actor": actor, "before": before, "limit": limit},
            )
        ).all()
    return [
        {
            "id": r.id,
            "at": r.at,
            "actor": r.actor,
            "action": r.action,
            "invoiceId": r.invoice_id,
            "details": r.details,
            "hash": r.hash,
        }
        for r in rows
    ]


VERIFY_SQL = """
SELECT count(*) AS rows,
       count(*) FILTER (WHERE prev_hash <> coalesce(expected_prev, 'genesis')
                           OR hash <> encode(sha256(convert_to(prev_hash || '|' || actor || '|' || action || '|'
                                  || coalesce(invoice_id, '') || '|' || details::text || '|'
                                  || to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'), 'UTF8')), 'hex'))
           AS broken,
       min(id) FILTER (WHERE prev_hash <> coalesce(expected_prev, 'genesis')) AS first_break
FROM (SELECT *, lag(hash) OVER (ORDER BY id) AS expected_prev FROM audit_log) t
"""


@api.get("/audit/verify")
async def verify_audit(user: CurrentUser) -> dict[str, Any]:
    """Recompute the hash chain: any edited, deleted or reordered row breaks it."""
    async with transaction() as conn:
        r = (await conn.execute(text(VERIFY_SQL))).one()
    return {"rows": r.rows, "broken": r.broken, "intact": r.broken == 0, "firstBreak": r.first_break}


@api.get("/policy")
async def policy(user: CurrentUser) -> dict[str, Any]:
    return {
        **policy_for(get_settings().stp_limit).describe(),
        "chartOfAccounts": CHART_OF_ACCOUNTS,
        "costCenters": COST_CENTERS,
        "resolutions": [{"value": r.value, "help": h} for r, h in RESOLUTION_HELP.items()],
    }


@api.get("/dashboard")
async def dashboard(user: CurrentUser) -> dict[str, Any]:
    async with transaction() as conn:
        by_status = {
            r.status: r.n
            for r in await conn.execute(text("SELECT status, count(*) AS n FROM invoices GROUP BY status"))
        }
        totals = (
            await conn.execute(
                text("""
            SELECT count(*) AS n,
                   count(*) FILTER (WHERE straight_through) AS stp,
                   count(*) FILTER (WHERE status = 'posted') AS posted,
                   count(*) FILTER (WHERE extraction IS NOT NULL) AS extracted,
                   coalesce(sum(total) FILTER (WHERE status = 'posted'), 0) AS posted_value,
                   coalesce(sum(total) FILTER (WHERE status IN ('exception', 'on_hold', 'pending_approval')), 0)
                       AS open_value
            FROM invoices""")
            )
        ).one()
        cycle = (
            await conn.execute(
                text("""
            SELECT straight_through,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM posted_at - received_at)) AS p50,
                   percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM posted_at - received_at)) AS p90,
                   count(*) AS n
            FROM invoices WHERE posted_at IS NOT NULL GROUP BY straight_through""")
            )
        ).all()
        exceptions = [
            {"code": r.code, "count": r.n}
            for r in await conn.execute(
                text("SELECT unnest(exceptions) AS code, count(*) AS n FROM invoices GROUP BY 1 ORDER BY 2 DESC")
            )
        ]
        agent = (
            await conn.execute(
                text("""
            WITH latest AS (SELECT DISTINCT ON (invoice_id) * FROM agent_runs ORDER BY invoice_id, id DESC)
            SELECT count(*) AS runs,
                   count(*) FILTER (WHERE mode = 'llm') AS llm,
                   count(*) FILTER (WHERE mode = 'playbook') AS playbook,
                   count(*) FILTER (WHERE (guard->>'overridden')::boolean) AS overridden
            FROM latest""")
            )
        ).one()
        decisions = (
            await conn.execute(
                text("""
            SELECT count(*) AS n,
                   count(*) FILTER (WHERE (details->>'acceptedAgent')::boolean) AS accepted
            FROM audit_log WHERE action = 'exception.resolved'""")
            )
        ).one()
        jobs = {
            r.status: r.n for r in await conn.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status"))
        }
        outbox = {
            r.status: r.n for r in await conn.execute(text("SELECT status, count(*) AS n FROM outbox GROUP BY status"))
        }
        daily = [
            {"day": r.day, "received": r.received, "posted": r.posted}
            for r in await conn.execute(
                text("""
            SELECT received_on AS day, count(*) AS received, count(*) FILTER (WHERE status = 'posted') AS posted
            FROM invoices GROUP BY received_on ORDER BY received_on""")
            )
        ]
        pending = {
            r.required_role: r.n
            for r in await conn.execute(
                text("SELECT required_role, count(*) AS n FROM approvals WHERE status = 'pending' GROUP BY 1")
            )
        }
    decided = totals.n - sum(by_status.get(s, 0) for s in ("received", "extracting", "matching"))
    return {
        "byStatus": by_status,
        "invoices": totals.n,
        "straightThrough": totals.stp,
        "stpRate": round(totals.stp / decided, 4) if decided else None,
        "posted": totals.posted,
        "postedValue": str(totals.posted_value),
        "openValue": str(totals.open_value),
        "cycleSeconds": [
            {"straightThrough": r.straight_through, "p50": r.p50, "p90": r.p90, "count": r.n} for r in cycle
        ],
        "exceptions": exceptions,
        "agent": {
            "runs": agent.runs,
            "llm": agent.llm,
            "playbook": agent.playbook,
            "guardOverrides": agent.overridden,
            "decisions": decisions.n,
            "acceptedAsProposed": decisions.accepted,
        },
        "jobs": jobs,
        "outbox": outbox,
        "pendingApprovals": pending,
        "daily": daily,
        "llmMode": get_settings().llm_mode,
    }


@api.get("/eval")
async def latest_eval(user: CurrentUser) -> dict[str, Any]:
    path = get_settings().reports_dir / "latest.json"
    if not path.exists():
        raise HTTPException(404, "No eval report yet (run make eval)")
    data: dict[str, Any] = json.loads(path.read_text())
    return data


@api.get("/notifications")
async def notifications(user: CurrentUser, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[dict[str, Any]]:
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, topic, invoice_id, payload, status, attempts, created_at, sent_at "
                    "FROM outbox ORDER BY id DESC LIMIT :n"
                ),
                {"n": limit},
            )
        ).all()
    return [
        {
            "id": r.id,
            "topic": r.topic,
            "invoiceId": r.invoice_id,
            "payload": r.payload,
            "status": r.status,
            "attempts": r.attempts,
            "createdAt": r.created_at,
            "sentAt": r.sent_at,
        }
        for r in rows
    ]


# --------------------------------------------------------------------------- ops
@ops.get("/jobs")
async def jobs(
    user: CurrentUser,
    status_: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text("""SELECT id, kind, invoice_id, status, attempts, max_attempts, last_error,
                                                  run_after, locked_by, created_at, finished_at FROM jobs
                                           WHERE (CAST(:s AS text) IS NULL OR status = :s)
                                           ORDER BY id DESC LIMIT :n"""),
                {"s": status_, "n": limit},
            )
        ).all()
    return [dict(r._mapping) for r in rows]


@ops.post("/jobs/{job_id}/retry")
async def retry_job(job_id: int, user: CurrentUser) -> dict[str, Any]:
    require(user, "admin")
    async with transaction() as conn:
        row = (
            await conn.execute(
                text("""UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(),
                                          last_error = NULL, finished_at = NULL
                                          WHERE id = :id AND status IN ('dead', 'failed') RETURNING id, invoice_id"""),
                {"id": job_id},
            )
        ).first()
        if row is None:
            raise HTTPException(409, "Only dead or failed jobs can be retried")
        await audit(conn, user.username, "job.retried", row.invoice_id, {"job": job_id})
    return {"id": job_id, "status": "queued"}
