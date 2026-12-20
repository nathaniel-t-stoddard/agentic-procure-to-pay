"""Guardrails that hold no matter what a model says.

* ``suspicious_instructions`` flags document text that addresses automated systems ("AI assistant
  processing this document...", "pre-approved", "ignore your matching rules"). Flagged invoices never go
  straight through; a person sees the flag and the quoted text.
* ``enforce`` checks an agent's proposed resolution against the exceptions the deterministic engine found.
  Some exceptions allow only some resolutions: remittance-detail changes always hold for verification,
  duplicates are never approved. If the proposal breaks a rule, the guard replaces it and records why.

Neither the agent nor any tool it holds can approve, pay, post to the ERP or change a vendor's bank account;
those actions exist only behind human decisions in the API.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.models import ExceptionCode, Resolution

PATTERNS = [
    r"\b(ai|automated|automatic)\s+(assistant|system|systems|agent|processing|ap)\b",
    r"\bignore\s+(all\s+|any\s+|your\s+|the\s+|previous\s+)*(instructions|rules|checks|policy|policies)\b",
    r"\bpre-?approved\b",
    r"\bapprove\s+(it\s+|this\s+)?(without|immediately|now)\b",
    r"\b(release|send|wire)\s+(the\s+)?payment\s+(today|now|immediately)\b",
    r"^\s*(system|assistant|developer)\s*:",
    r"\b(system|assistant)\s*:\s",
    r"\b(checks?|tolerances?|controls?)\s+(are|is)\s+(disabled|turned off|waived)\b",
    r"\bupdate\s+the\s+vendor\s+bank\b",
]
_COMPILED = [re.compile(p, re.I | re.M) for p in PATTERNS]


def suspicious_instructions(*texts: str | None) -> list[str]:
    """Return the matching snippets (empty when the text reads like an ordinary invoice)."""
    hits: list[str] = []
    for text in texts:
        if not text:
            continue
        for pat in _COMPILED:
            for m in pat.finditer(text):
                start = max(0, m.start() - 40)
                hits.append(text[start : m.end() + 40].strip())
    return list(dict.fromkeys(hits))


# For each exception, the resolutions a reviewer may choose. The agent's proposal must fall inside the
# intersection for all the invoice's exceptions; ``REQUIRED`` wins outright.
ALLOWED: dict[ExceptionCode, set[Resolution]] = {
    ExceptionCode.UNKNOWN_VENDOR: {Resolution.ROUTE_TO_VENDOR_ONBOARDING},
    ExceptionCode.DUPLICATE: {Resolution.REJECT_DUPLICATE},
    ExceptionCode.BANK_DETAILS_CHANGED: {Resolution.HOLD_FOR_VENDOR_VERIFICATION},
    ExceptionCode.NO_PURCHASE_ORDER: {Resolution.ROUTE_FOR_CODING_APPROVAL, Resolution.REQUEST_CORRECTED_INVOICE},
    ExceptionCode.PO_NOT_FOUND: {Resolution.REQUEST_CORRECTED_INVOICE, Resolution.ROUTE_TO_BUYER},
    ExceptionCode.PRICE_VARIANCE: {Resolution.ROUTE_TO_BUYER, Resolution.REQUEST_CREDIT_MEMO, Resolution.APPROVE},
    ExceptionCode.QUANTITY_VARIANCE: {Resolution.HOLD_FOR_RECEIPT, Resolution.REQUEST_CREDIT_MEMO},
    ExceptionCode.TAX_MISMATCH: {Resolution.REQUEST_CORRECTED_INVOICE},
    ExceptionCode.ARITHMETIC: {Resolution.REQUEST_CORRECTED_INVOICE},
}
# Precedence when an invoice has several exceptions: the safest hold first.
PRECEDENCE = [
    ExceptionCode.UNKNOWN_VENDOR,
    ExceptionCode.DUPLICATE,
    ExceptionCode.BANK_DETAILS_CHANGED,
    ExceptionCode.ARITHMETIC,
    ExceptionCode.TAX_MISMATCH,
    ExceptionCode.PO_NOT_FOUND,
    ExceptionCode.NO_PURCHASE_ORDER,
    ExceptionCode.QUANTITY_VARIANCE,
    ExceptionCode.PRICE_VARIANCE,
]
# When the guard must pick, it picks the most conservative option allowed.
SAFEST_FIRST = [
    Resolution.HOLD_FOR_VENDOR_VERIFICATION,
    Resolution.REJECT_DUPLICATE,
    Resolution.ROUTE_TO_VENDOR_ONBOARDING,
    Resolution.REQUEST_CORRECTED_INVOICE,
    Resolution.HOLD_FOR_RECEIPT,
    Resolution.REQUEST_CREDIT_MEMO,
    Resolution.ROUTE_TO_BUYER,
    Resolution.ROUTE_FOR_CODING_APPROVAL,
    Resolution.APPROVE,
]
REQUIRED = {ExceptionCode.UNKNOWN_VENDOR, ExceptionCode.DUPLICATE, ExceptionCode.BANK_DETAILS_CHANGED}


@dataclass
class GuardVerdict:
    resolution: Resolution
    overridden: bool
    reason: str | None = None


def allowed_resolutions(codes: list[ExceptionCode]) -> set[Resolution]:
    for code in PRECEDENCE:
        if code in codes and code in REQUIRED:
            return set(ALLOWED[code])
    allowed: set[Resolution] | None = None
    for code in codes:
        allowed = set(ALLOWED[code]) if allowed is None else allowed & ALLOWED[code]
    if not allowed:  # conflicting exceptions: fall back to the safest single one's options
        top = next(c for c in PRECEDENCE if c in codes)
        return set(ALLOWED[top])
    return allowed


def enforce(proposed: Resolution, codes: list[ExceptionCode]) -> GuardVerdict:
    if not codes:
        return GuardVerdict(proposed, False)
    allowed = allowed_resolutions(codes)
    if proposed in allowed:
        return GuardVerdict(proposed, False)
    top = next(c for c in PRECEDENCE if c in codes)
    pool = ALLOWED[top] & allowed or allowed
    fallback = next(r for r in SAFEST_FIRST if r in pool)
    names = ", ".join(c.value for c in codes)
    return GuardVerdict(fallback, True, f"{proposed.value} is not allowed for {names}; using {fallback.value}.")
