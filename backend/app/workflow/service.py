"""Invoice state changes, approval chains and separation of duties.

Every function here runs inside one database transaction that also appends to the audit log and, where
someone must be told, writes to the outbox. State moves only along ``TRANSITIONS``; an update that finds the
invoice in an unexpected state changes nothing and raises ``Conflict`` (optimistic concurrency on status).

Human decisions that move money or change where it goes are enforced here, not in the UI:
* an exception's resolution must be one the guard allows for its exceptions (people included);
* approvals happen in order, by the role the policy requires for the amount;
* nobody approves two steps of the same invoice, and whoever resolved the exception can't approve payment;
* a remittance change needs an AP manager and a controller, each recording how it was verified.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.guard import allowed_resolutions
from app.core.security import User
from app.db.session import audit
from app.domain.models import ExceptionCode, Flag, MatchResult, Resolution
from app.domain.policy import Policy
from app.integrations.gateways import PriorInvoice
from app.workflow.queue import enqueue, notify

TRANSITIONS: dict[str, set[str]] = {
    "received": {"extracting", "needs_entry"},
    "extracting": {"matching", "needs_entry", "extracting"},
    "needs_entry": {"matching"},
    "matching": {"exception", "pending_approval", "approved", "matching"},
    "exception": {"pending_approval", "on_hold", "rejected", "matching"},
    "pending_approval": {"approved", "rejected", "matching"},
    "on_hold": {"matching", "pending_approval", "rejected"},
    "approved": {"posting"},
    "posting": {"posted", "posting", "failed"},
    "posted": set(),
    "rejected": set(),
    "failed": {"posting"},
}
HOLD_REASONS: dict[Resolution, str] = {
    Resolution.ROUTE_TO_BUYER: "Waiting for the buyer to confirm the price change",
    Resolution.REQUEST_CREDIT_MEMO: "Waiting for a credit memo from the vendor",
    Resolution.HOLD_FOR_RECEIPT: "Waiting for the in-transit goods to be received",
    Resolution.ROUTE_TO_VENDOR_ONBOARDING: "Waiting for procurement to onboard the vendor",
    Resolution.HOLD_FOR_VENDOR_VERIFICATION: "Waiting for two-person verification of new bank details",
    Resolution.REQUEST_CORRECTED_INVOICE: "Waiting for a corrected invoice from the vendor",
}


class Conflict(Exception):
    pass


class Forbidden(Exception):
    pass


async def transition(
    conn: AsyncConnection,
    invoice_id: str,
    to: str,
    actor: str,
    action: str,
    details: dict[str, Any] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    allowed_from = [s for s, targets in TRANSITIONS.items() if to in targets]
    assignments: list[str] = []
    params: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in UPDATABLE:
            raise ValueError(f"not an updatable invoice field: {key}")
        if key in JSON_FIELDS:
            assignments.append(f", {key} = CAST(:f_{key} AS jsonb)")
            params[f"f_{key}"] = json.dumps(value, default=str)
        else:
            assignments.append(f", {key} = :f_{key}")
            params[f"f_{key}"] = value
    sets = "".join(assignments)
    row = (
        await conn.execute(
            text(f"""UPDATE invoices SET status = :to, version = version + 1, updated_at = now()
                 {sets}
                 WHERE id = :id AND status = ANY(:from) RETURNING id, status, version"""),  # noqa: S608
            {"to": to, "id": invoice_id, "from": allowed_from, **params},
        )
    ).first()
    if row is None:
        current = (await conn.execute(text("SELECT status FROM invoices WHERE id = :id"), {"id": invoice_id})).first()
        raise Conflict(f"{invoice_id} is {current.status if current else 'missing'}; cannot move to {to}")
    await audit(conn, actor, action, invoice_id, {"to": to, **(details or {})})
    return {"id": row.id, "status": row.status, "version": row.version}


JSON_FIELDS = {"extraction", "match"}
UPDATABLE = JSON_FIELDS | {
    "vendor_id",
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "due_date",
    "total",
    "currency",
    "po_number",
    "extraction_method",
    "confidence",
    "exceptions",
    "flags",
    "resolution",
    "hold_reason",
    "straight_through",
    "erp_document",
    "decided_at",
    "posted_at",
}


async def load(conn: AsyncConnection, invoice_id: str, *, lock: bool = False) -> Any:
    row = (
        await conn.execute(
            text("SELECT * FROM invoices WHERE id = :id" + (" FOR UPDATE" if lock else "")),  # noqa: S608
            {"id": invoice_id},
        )
    ).first()
    if row is None:
        raise LookupError(invoice_id)
    return row


class DbHistory:
    """Invoices already on file from a vendor, as the match engine and agent see them.

    That is every invoice from the vendor that arrived earlier, plus any that arrived later but were already
    decided. A later arrival can be decided first when the earlier copy was a scan waiting for manual entry;
    counting it means whichever copy is matched second is caught as the duplicate, so neither order pays
    twice. Later arrivals still in flight are left to catch this one themselves, so two copies matched at the
    same moment don't both get flagged.
    """

    def __init__(self, conn: AsyncConnection, before: Any = None) -> None:
        self.conn, self.before = conn, before

    async def prior_invoices(self, vendor_id: str) -> list[PriorInvoice]:
        rows = await self.conn.execute(
            text("""SELECT id, invoice_number, invoice_date, total, po_number, status, match FROM invoices
                    WHERE vendor_id = :v AND invoice_number IS NOT NULL
                      AND (CAST(:before AS timestamptz) IS NULL OR received_at < :before
                           OR status NOT IN ('received', 'extracting', 'needs_entry', 'matching'))
                    ORDER BY received_at"""),
            {"v": vendor_id, "before": self.before},
        )
        out = []
        for r in rows:
            billed = {
                int(ln["po_line"]): Decimal(ln["billed_qty"])
                for ln in (r.match or {}).get("lines", [])
                if ln.get("po_line") is not None
            }
            out.append(
                PriorInvoice(r.id, r.invoice_number, r.invoice_date, Decimal(r.total), r.po_number, r.status, billed)
            )
        return out


def stp_eligible(match: MatchResult, total: Decimal, policy: Policy) -> tuple[bool, list[str]]:
    reasons = []
    if match.exceptions:
        reasons.append("match exceptions")
    if match.flags:
        reasons.append("flags: " + ", ".join(f.value for f in match.flags))
    if total > policy.stp_limit:
        reasons.append(f"total {total} over the straight-through limit {policy.stp_limit}")
    return not reasons, reasons


async def create_chain(conn: AsyncConnection, invoice_id: str, roles: list[str], first_kind: str = "payment") -> None:
    await conn.execute(
        text(
            "UPDATE approvals SET status = 'cancelled' WHERE invoice_id = :id AND status = 'pending' "
            "AND kind IN ('payment', 'coding')"
        ),
        {"id": invoice_id},
    )
    base = (
        await conn.execute(
            text("SELECT coalesce(max(step), 0) FROM approvals WHERE invoice_id = :id"), {"id": invoice_id}
        )
    ).scalar_one()
    for i, role in enumerate(roles, start=1):
        await conn.execute(
            text("INSERT INTO approvals (invoice_id, kind, step, required_role) VALUES (:id, :kind, :step, :role)"),
            {"id": invoice_id, "kind": first_kind if i == 1 else "payment", "step": base + i, "role": role},
        )


async def route_after_match(
    conn: AsyncConnection,
    invoice_id: str,
    match: MatchResult,
    total: Decimal,
    policy: Policy,
    attempt_key: str,
    had_exception: bool = False,
) -> str:
    """matching -> exception | approved (straight through) | pending_approval."""
    match_json = match.model_dump(mode="json")
    common = {
        "match": match_json,
        "vendor_id": match.vendor_id,
        "exceptions": match.codes,
        "flags": [f.value for f in match.flags],
        "po_number": match.po_number,
    }
    if match.exceptions:
        await transition(
            conn, invoice_id, "exception", "system:matcher", "match.exceptions", {"exceptions": match.codes}, **common
        )
        await enqueue(conn, "agent", invoice_id, f"agent:{invoice_id}:{attempt_key}")
        return "exception"
    ok, reasons = stp_eligible(match, total, policy)
    if had_exception:
        ok, reasons = False, [*reasons, "had an exception earlier"]
    if ok:
        await transition(
            conn,
            invoice_id,
            "approved",
            "system:stp",
            "invoice.approved",
            {"straightThrough": True, "policy": policy.version},
            straight_through=True,
            decided_at=_now(),
            **common,
        )
        await enqueue(conn, "post", invoice_id, f"post:{invoice_id}")
        return "approved"
    roles = policy.approval_chain(total)
    await transition(
        conn,
        invoice_id,
        "pending_approval",
        "system:router",
        "approval.routed",
        {"roles": roles, "notStraightThrough": reasons},
        **common,
    )
    await create_chain(conn, invoice_id, roles)
    if Flag.SUSPICIOUS_INSTRUCTIONS in match.flags:
        await notify(
            conn,
            "slack",
            invoice_id,
            {
                "channel": "#ap-controls",
                "text": f"{invoice_id} contains text addressed to automated systems. Held for human approval.",
            },
        )
    return "pending_approval"


def _now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


# --------------------------------------------------------------------------- human decisions
@dataclass
class EmailDraft:
    to: str
    subject: str
    body: str


async def resolve_exception(
    conn: AsyncConnection,
    user: User,
    invoice_id: str,
    resolution: Resolution,
    policy: Policy,
    comment: str | None = None,
    email: EmailDraft | None = None,
    coding: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not user.has("ap_clerk", "ap_manager"):
        raise Forbidden("Only AP staff resolve exceptions")
    inv = await load(conn, invoice_id, lock=True)
    if inv.status != "exception":
        raise Conflict(f"{invoice_id} is {inv.status}, not awaiting an exception decision")
    codes = [ExceptionCode(c) for c in inv.exceptions]
    allowed = allowed_resolutions(codes)
    if resolution not in allowed:
        raise Forbidden(
            f"{resolution.value} isn't allowed for {', '.join(c.value for c in codes)}; "
            f"choose one of {sorted(r.value for r in allowed)}"
        )
    run = (
        await conn.execute(
            text("SELECT id, proposal FROM agent_runs WHERE invoice_id = :id ORDER BY id DESC LIMIT 1"),
            {"id": invoice_id},
        )
    ).first()
    proposed = (run.proposal or {}).get("resolution") if run else None
    details = {
        "resolution": resolution.value,
        "agentProposed": proposed,
        "acceptedAgent": proposed == resolution.value,
        "comment": comment,
    }
    total = Decimal(inv.total)

    if resolution == Resolution.APPROVE:
        roles = policy.approval_chain(total, after_exception=True)
        out = await transition(
            conn,
            invoice_id,
            "pending_approval",
            user.username,
            "exception.resolved",
            details,
            resolution=resolution.value,
            hold_reason=None,
        )
        await create_chain(conn, invoice_id, roles)
    elif resolution == Resolution.ROUTE_FOR_CODING_APPROVAL:
        if not coding:
            raise Conflict("Coding approval needs GL coding lines")
        roles = policy.approval_chain(total, after_exception=True)
        match = dict(inv.match or {})
        match["coding"] = coding
        out = await transition(
            conn,
            invoice_id,
            "pending_approval",
            user.username,
            "exception.resolved",
            {**details, "coding": coding},
            resolution=resolution.value,
            match=match,
        )
        await create_chain(conn, invoice_id, roles, first_kind="coding")
    elif resolution == Resolution.REJECT_DUPLICATE:
        out = await transition(
            conn,
            invoice_id,
            "rejected",
            user.username,
            "exception.resolved",
            details,
            resolution=resolution.value,
            decided_at=_now(),
        )
    else:
        out = await transition(
            conn,
            invoice_id,
            "on_hold",
            user.username,
            "exception.resolved",
            details,
            resolution=resolution.value,
            hold_reason=HOLD_REASONS[resolution],
        )
        if resolution == Resolution.HOLD_FOR_VENDOR_VERIFICATION:
            await conn.execute(
                text(
                    "UPDATE approvals SET status = 'cancelled' WHERE invoice_id = :id AND "
                    "kind = 'bank_change' AND status = 'pending'"
                ),
                {"id": invoice_id},
            )
            base = (
                await conn.execute(
                    text("SELECT coalesce(max(step), 0) FROM approvals WHERE invoice_id = :id"), {"id": invoice_id}
                )
            ).scalar_one()
            for i, role in enumerate(policy.bank_change_roles, start=1):
                await conn.execute(
                    text(
                        "INSERT INTO approvals (invoice_id, kind, step, required_role) "
                        "VALUES (:id, 'bank_change', :step, :role)"
                    ),
                    {"id": invoice_id, "step": base + i, "role": role},
                )
            await notify(
                conn,
                "slack",
                invoice_id,
                {
                    "channel": "#ap-controls",
                    "text": f"{invoice_id}: remittance change requested by {inv.vendor_name}. Needs callback "
                    "verification and two approvers (AP manager, controller).",
                },
            )
        elif resolution == Resolution.ROUTE_TO_BUYER:
            await conn.execute(
                text(
                    "INSERT INTO approvals (invoice_id, kind, step, required_role) VALUES "
                    "(:id, 'price_change', (SELECT coalesce(max(step), 0) + 1 FROM approvals "
                    "WHERE invoice_id = :id), 'buyer')"
                ),
                {"id": invoice_id},
            )
            await notify(
                conn,
                "slack",
                invoice_id,
                {
                    "channel": "#procurement",
                    "text": f"{invoice_id} ({inv.vendor_name}, {inv.po_number}) was billed at a new price. "
                    "The buyer needs to confirm it.",
                },
            )
        elif resolution == Resolution.ROUTE_TO_VENDOR_ONBOARDING:
            await notify(
                conn,
                "slack",
                invoice_id,
                {
                    "channel": "#procurement",
                    "text": f"{invoice_id}: invoice from {inv.vendor_name}, which isn't in the vendor master. "
                    "Please onboard or reject.",
                },
            )
    if email is not None:
        await notify(
            conn,
            "email",
            invoice_id,
            {"to": email.to, "subject": email.subject, "body": email.body, "approvedBy": user.username},
        )
        await audit(conn, user.username, "email.queued", invoice_id, {"to": email.to, "subject": email.subject})
    return out


async def approve_step(
    conn: AsyncConnection,
    user: User,
    approval_id: int,
    approve: bool,
    policy: Policy,
    comment: str | None = None,
    verification: str | None = None,
) -> dict[str, Any]:
    step = (await conn.execute(text("SELECT * FROM approvals WHERE id = :id FOR UPDATE"), {"id": approval_id})).first()
    if step is None:
        raise LookupError(str(approval_id))
    if step.status != "pending":
        raise Conflict(f"Approval {approval_id} is already {step.status}")
    if not user.has(step.required_role):
        raise Forbidden(f"This step needs the {step.required_role} role")
    inv = await load(conn, step.invoice_id, lock=True)
    earlier = (
        await conn.execute(
            text(
                "SELECT count(*) FROM approvals WHERE invoice_id = :id AND kind = :kind AND step < :step "
                "AND status = 'pending'"
            ),
            {"id": step.invoice_id, "kind": step.kind, "step": step.step},
        )
    ).scalar_one()
    if step.kind in ("payment", "coding") and earlier:
        raise Conflict("Earlier approval steps are still pending")
    # Separation of duties: one approval per person per kind of step, and whoever approved a bank-account
    # change can't also release the payment that would go to that account.
    mine = (
        await conn.execute(
            text(
                "SELECT count(*) FROM approvals WHERE invoice_id = :id AND decided_by = :u "
                "AND status = 'approved' AND (kind = :kind OR (:kind = 'payment' AND kind = 'bank_change'))"
            ),
            {"id": step.invoice_id, "u": user.username, "kind": step.kind},
        )
    ).scalar_one()
    if mine:
        raise Forbidden("You already approved a step of this invoice; another person must approve this one")
    if step.kind in ("payment", "coding"):
        resolver = (
            await conn.execute(
                text(
                    "SELECT actor FROM audit_log WHERE invoice_id = :id AND action = "
                    "'exception.resolved' ORDER BY id DESC LIMIT 1"
                ),
                {"id": step.invoice_id},
            )
        ).scalar_one_or_none()
        if resolver == user.username:
            raise Forbidden("You resolved this invoice's exception, so someone else must approve its payment")
    if step.kind == "bank_change" and approve and (not verification or len(verification.strip()) < 15):
        raise Conflict("Record how you verified the new bank details (who you called, at which number on file)")

    status = "approved" if approve else "rejected"
    await conn.execute(
        text("UPDATE approvals SET status = :s, decided_by = :u, decided_at = now(), comment = :c WHERE id = :id"),
        {"s": status, "u": user.username, "c": verification or comment, "id": approval_id},
    )
    await audit(
        conn,
        user.username,
        f"approval.{status}",
        step.invoice_id,
        {
            "approvalId": approval_id,
            "kind": step.kind,
            "step": step.step,
            "role": step.required_role,
            "comment": comment,
            "verification": verification,
        },
    )
    pending = (
        await conn.execute(
            text("SELECT count(*) FROM approvals WHERE invoice_id = :id AND kind = :kind AND status = 'pending'"),
            {"id": step.invoice_id, "kind": step.kind},
        )
    ).scalar_one()
    result: dict[str, Any] = {"approval": approval_id, "status": status, "invoice": step.invoice_id}

    if not approve:
        await conn.execute(
            text("UPDATE approvals SET status = 'cancelled' WHERE invoice_id = :id AND status = 'pending'"),
            {"id": step.invoice_id},
        )
        if inv.status in ("pending_approval", "on_hold"):
            await transition(
                conn,
                step.invoice_id,
                "rejected",
                user.username,
                "invoice.rejected",
                {"step": step.kind, "comment": comment},
                decided_at=_now(),
            )
        result["invoiceStatus"] = "rejected"
        return result
    if pending:
        return result
    if step.kind in ("payment", "coding"):
        await transition(
            conn,
            step.invoice_id,
            "approved",
            user.username,
            "invoice.approved",
            {"chainComplete": True},
            decided_at=_now(),
        )
        await enqueue(conn, "post", step.invoice_id, f"post:{step.invoice_id}")
        result["invoiceStatus"] = "approved"
    elif step.kind == "bank_change":
        approvers = [
            r.decided_by
            for r in await conn.execute(
                text(
                    "SELECT decided_by FROM approvals WHERE invoice_id = :id AND kind = 'bank_change' "
                    "AND status = 'approved' ORDER BY step"
                ),
                {"id": step.invoice_id},
            )
        ]
        await enqueue(
            conn,
            "bank_change",
            step.invoice_id,
            f"bank_change:{step.invoice_id}:{inv.version}",
            {"approvedBy": approvers, "verification": verification},
        )
        result["invoiceStatus"] = "bank change queued"
    elif step.kind == "price_change":
        roles = policy.approval_chain(Decimal(inv.total), after_exception=True)
        await transition(
            conn,
            step.invoice_id,
            "pending_approval",
            user.username,
            "price.confirmed",
            {"comment": comment},
            hold_reason=None,
        )
        await create_chain(conn, step.invoice_id, roles)
        result["invoiceStatus"] = "pending_approval"
    return result


async def request_rematch(conn: AsyncConnection, actor: str, invoice_id: str, reason: str) -> dict[str, Any]:
    inv = await load(conn, invoice_id, lock=True)
    # needs_entry -> matching belongs to manual entry: an invoice nobody has keyed in has nothing to match, and
    # a queued match job would only fail its retries and leave the invoice stuck in matching.
    if inv.status == "needs_entry" or not (inv.extraction or {}).get("invoice"):
        raise Conflict(f"{invoice_id} has not been keyed in yet; enter it first")
    out = await transition(conn, invoice_id, "matching", actor, "invoice.rematch", {"reason": reason}, hold_reason=None)
    await conn.execute(
        text("UPDATE approvals SET status = 'cancelled' WHERE invoice_id = :id AND status = 'pending'"),
        {"id": invoice_id},
    )
    await enqueue(conn, "match", invoice_id, f"match:{invoice_id}:v{inv.version + 1}")
    return out
