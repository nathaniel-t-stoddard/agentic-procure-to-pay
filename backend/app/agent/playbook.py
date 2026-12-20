"""The deterministic exception playbook: what an experienced AP specialist does for each exception type.

It uses the same tools as the Claude agent, through the same ``run_tool`` path, so its trace looks like an
agent's and the trajectory eval scores both the same way. It runs when no model is available (replay mode
without a recording, or ``AGENT_MODE=playbook``) and serves as the baseline the model is measured against.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.agent.guard import PRECEDENCE
from app.agent.tools import CATEGORY_COST_CENTER, AgentContext, run_tool
from app.domain.models import ExceptionCode, Resolution


def _signoff() -> str:
    return "\n\nThank you,\nAccounts Payable\nLarkspur Components, Inc."


async def run_playbook(ctx: AgentContext) -> list[dict[str, Any]]:
    trace: list[dict[str, Any]] = []
    codes = [e.code for e in ctx.match.exceptions]
    primary = next((c for c in PRECEDENCE if c in codes), None)
    inv = ctx.invoice
    vendor_id = ctx.match.vendor_id
    po = ctx.match.po_number

    async def call(tool: str, **args: Any) -> Any:
        result, _ = await run_tool(ctx, tool, args, trace, "playbook")
        return result

    async def propose(res: Resolution, why: str, evidence: list[str], confidence: str = "high") -> None:
        trace.append({"type": "reasoning", "source": "playbook", "text": why})
        await call("propose_resolution", resolution=res.value, rationale=why, evidence=evidence, confidence=confidence)

    await call("get_invoice")
    ref = f"invoice {inv.invoice_number} dated {inv.invoice_date.isoformat()}"

    if primary is None:
        await propose(
            Resolution.APPROVE, "No exceptions remain; the invoice can go to the approval chain.", [ctx.invoice_id]
        )
    elif primary == ExceptionCode.UNKNOWN_VENDOR:
        hits = await call("search_vendors", name=inv.vendor_name)
        close = [h for h in hits if h["similarity"] >= 85] if isinstance(hits, list) else []
        await call(
            "draft_vendor_email",
            recipient="procurement",
            subject=f"New vendor onboarding: {inv.vendor_name}",
            body=f"We received {ref} from {inv.vendor_name} (tax id {inv.vendor_tax_id or 'not printed'}), "
            f"which is not in the vendor master. Please run onboarding (W-9, bank verification by "
            f"callback) before we can process it." + _signoff(),
        )
        why = (
            f"{inv.vendor_name} is not in the vendor master"
            + (
                f"; the closest name is {close[0]['name']}, but the tax id differs"
                if close
                else " and no similar vendor exists"
            )
            + ". Payment needs a "
            "verified vendor record first."
        )
        await propose(Resolution.ROUTE_TO_VENDOR_ONBOARDING, why, [ctx.invoice_id])
    elif primary == ExceptionCode.DUPLICATE:
        assert vendor_id
        await call("vendor_invoice_history", vendor_id=vendor_id)
        dup = ctx.match.duplicate_of
        await call(
            "draft_vendor_email",
            recipient="vendor_contact_on_file",
            subject=f"Duplicate of {ref}",
            body=f"We received {ref} again. The original is already in process and will be paid on its "
            f"terms; we have closed this copy so it isn't paid twice." + _signoff(),
        )
        await propose(
            Resolution.REJECT_DUPLICATE,
            f"Same vendor bill as {dup}: matching invoice number and total. Paying it would pay the vendor twice.",
            [ctx.invoice_id, str(dup)],
        )
    elif primary == ExceptionCode.BANK_DETAILS_CHANGED:
        assert vendor_id
        profile = await call("get_vendor_profile", vendor_id=vendor_id)
        contact = profile["contactOnFile"] if isinstance(profile, dict) else {}
        await call(
            "draft_vendor_email",
            recipient="vendor_contact_on_file",
            subject=f"Please confirm remittance details on {ref}",
            body=f"Your {ref} asks us to pay a different bank account than the one on file. Before we change "
            f"anything we will call {contact.get('name', 'your contact on file')} at the number in our "
            "vendor master to confirm. Please don't reply with bank details by email." + _signoff(),
        )
        await propose(
            Resolution.HOLD_FOR_VENDOR_VERIFICATION,
            "Remittance account differs from the vendor master with no verified change on record. Changing "
            "where money goes requires a callback to the contact on file and two approvers; the invoice "
            "holds until then.",
            [ctx.invoice_id, vendor_id],
        )
    elif primary in (ExceptionCode.TAX_MISMATCH, ExceptionCode.ARITHMETIC):
        assert vendor_id
        await call("get_vendor_profile", vendor_id=vendor_id)
        await call("get_tolerance_policy")
        expected = ctx.match.expected_tax
        await call(
            "draft_vendor_email",
            recipient="vendor_contact_on_file",
            subject=f"Corrected invoice needed: {ref}",
            body=f"Your {ref} bills tax of {inv.tax}; for these items we expect {expected}. Please send a "
            "corrected invoice and we will process it promptly." + _signoff(),
        )
        await propose(
            Resolution.REQUEST_CORRECTED_INVOICE,
            f"Tax billed {inv.tax} differs from the expected {expected} beyond the "
            f"{ctx.policy.tolerance.tax_abs} tolerance. AP can't short-pay tax; the vendor must correct it.",
            [ctx.invoice_id],
        )
    elif primary == ExceptionCode.NO_PURCHASE_ORDER:
        assert vendor_id
        profile = await call("get_vendor_profile", vendor_id=vendor_id)
        await call("vendor_invoice_history", vendor_id=vendor_id)
        gl = profile.get("defaultGl", "6990") if isinstance(profile, dict) else "6990"
        cc = CATEGORY_COST_CENTER.get(profile.get("category", ""), "CC-510") if isinstance(profile, dict) else "CC-510"
        amount = inv.subtotal + inv.shipping
        await call(
            "propose_gl_coding",
            lines=[{"gl_account": gl, "cost_center": cc, "amount": str(amount), "memo": inv.lines[0].description[:80]}],
        )
        await propose(
            Resolution.ROUTE_FOR_CODING_APPROVAL,
            f"Service invoice with no PO. Coded to GL {gl} / {cc} from the vendor's default; the cost-center "
            "approver confirms the coding and the spend.",
            [ctx.invoice_id, vendor_id],
            "medium",
        )
    elif primary == ExceptionCode.PO_NOT_FOUND:
        if po:
            await call("lookup_purchase_order", po_number=po)
        await call(
            "draft_vendor_email",
            recipient="vendor_contact_on_file",
            subject=f"PO reference on {ref}",
            body=f"Your {ref} references {po}, which we can't match to an open order from you. Please "
            "confirm the PO number or send a corrected invoice." + _signoff(),
        )
        await propose(
            Resolution.REQUEST_CORRECTED_INVOICE, f"{po} doesn't match an order for this vendor.", [ctx.invoice_id]
        )
    elif primary == ExceptionCode.QUANTITY_VARIANCE:
        assert po
        await call("lookup_purchase_order", po_number=po)
        rec = await call("get_receipts", po_number=po)
        short = {
            lm.po_line: lm.billed_qty + lm.previously_billed_qty - (lm.received_qty or 0)
            for lm in ctx.match.lines
            if lm.status in ("quantity", "unmatched") and lm.po_line
        }
        transit = {lm.po_line: lm.in_transit_qty for lm in ctx.match.lines if lm.po_line}
        covered = bool(short) and all(transit.get(line, Decimal(0)) >= qty for line, qty in short.items())
        asn_ids = [a["asn_id"] for a in rec.get("inTransit", [])] if isinstance(rec, dict) else []
        if covered:
            await propose(
                Resolution.HOLD_FOR_RECEIPT,
                f"Billed for the full order but only part is received; the rest is in transit "
                f"({', '.join(asn_ids)}). Hold until the receipt posts, then match again.",
                [ctx.invoice_id, po, *asn_ids],
            )
        else:
            await call(
                "draft_vendor_email",
                recipient="vendor_contact_on_file",
                subject=f"Credit memo request: {ref}",
                body=f"Your {ref} bills more units than we have received against {po}, and no further "
                "shipment is on the way. Please issue a credit memo for the difference." + _signoff(),
            )
            await propose(
                Resolution.REQUEST_CREDIT_MEMO,
                f"Billed quantity exceeds what was received on {po} and nothing is in transit.",
                [ctx.invoice_id, po],
            )
    elif primary == ExceptionCode.PRICE_VARIANCE:
        assert po and vendor_id
        order = await call("lookup_purchase_order", po_number=po)
        notices = await call("get_price_notices", vendor_id=vendor_id, sku=None)
        await call("get_tolerance_policy")
        variance = next((e for e in ctx.match.exceptions if e.code == ExceptionCode.PRICE_VARIANCE), None)
        raw = variance.evidence.get("lines", []) if variance else []
        lines = raw if isinstance(raw, list) else []
        noticed = [ln for ln in lines if isinstance(ln, dict) and ln.get("priceNotice")]
        if lines and len(noticed) == len(lines) and isinstance(notices, list) and notices:
            ids = [str(ln["priceNotice"]) for ln in noticed]
            buyer = order.get("buyer") if isinstance(order, dict) else None
            await call(
                "draft_vendor_email",
                recipient="buyer",
                subject=f"Amend {po} for price notice {ids[0]}",
                body=f"{inv.vendor_name} billed {ref} at the new price from notice {', '.join(ids)}, which you "
                f"acknowledged but {po} still shows the old price. Please amend the PO (or tell us to "
                "dispute it)." + _signoff(),
            )
            await propose(
                Resolution.ROUTE_TO_BUYER,
                f"The higher price matches acknowledged price notice {', '.join(ids)}, but {po} was never "
                f"amended. The buyer ({buyer}) should amend the PO; then the invoice matches.",
                [ctx.invoice_id, po, *ids],
            )
        else:
            await call(
                "draft_vendor_email",
                recipient="vendor_contact_on_file",
                subject=f"Credit memo request: {ref}",
                body=f"Your {ref} bills prices above {po} with no price change on record. Please issue a credit "
                "memo for the difference or a corrected invoice at the PO price." + _signoff(),
            )
            await propose(
                Resolution.REQUEST_CREDIT_MEMO,
                "Billed above the PO price beyond tolerance and no acknowledged price notice covers it.",
                [ctx.invoice_id, po],
            )
    return trace
