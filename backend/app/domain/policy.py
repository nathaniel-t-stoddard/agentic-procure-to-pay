"""AP policy as data: match tolerances, which categories are taxed, and the approval matrix.

One place, versioned with the code, read by the match engine, the approval router and the agent's
``tolerance_policy`` tool, so the agent explains decisions with the same numbers the engine used.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

POLICY_VERSION = "2026-12-01"


@dataclass(frozen=True)
class Tolerance:
    price_pct: Decimal = Decimal("0.02")  # per line, either direction
    price_abs_per_invoice: Decimal = Decimal("250.00")  # total price variance across the invoice
    qty_over_received: Decimal = Decimal(0)  # billing for goods not yet received is never in tolerance
    tax_abs: Decimal = Decimal("0.02")
    duplicate_window_days: int = 120


@dataclass(frozen=True)
class ApprovalBand:
    up_to: Decimal | None  # None = no upper bound
    roles: tuple[str, ...]  # approvals required, in order


@dataclass(frozen=True)
class Policy:
    version: str = POLICY_VERSION
    tax_rate: Decimal = Decimal("0.0700")
    taxable_categories: frozenset[str] = frozenset({"raw", "mro", "pack"})
    tolerance: Tolerance = field(default_factory=Tolerance)
    stp_limit: Decimal = Decimal("5000")
    bands: tuple[ApprovalBand, ...] = (
        ApprovalBand(Decimal("10000"), ("ap_manager",)),
        ApprovalBand(Decimal("25000"), ("controller",)),
        ApprovalBand(None, ("controller", "cfo")),
    )
    # Changing where money goes is never one person's call.
    bank_change_roles: tuple[str, ...] = ("ap_manager", "controller")
    gl_by_category: dict[str, str] = field(
        default_factory=lambda: {
            "raw": "5010",
            "mro": "6120",
            "pack": "5030",
            "freight": "6410",
            "it": "6720",
            "facilities": "6510",
        }
    )

    def approval_chain(self, total: Decimal, *, after_exception: bool = False) -> list[str]:
        """Roles that must approve, in order. Exceptions always get a manager's eyes, whatever the amount."""
        for band in self.bands:
            if band.up_to is None or total <= band.up_to:
                roles = list(band.roles)
                break
        if after_exception and "ap_manager" not in roles and "controller" not in roles:
            roles.insert(0, "ap_manager")
        return roles

    def describe(self) -> dict[str, Any]:
        tol = {k: str(v) for k, v in asdict(self.tolerance).items()}
        return {
            "version": self.version,
            "taxRate": str(self.tax_rate),
            "taxableCategories": sorted(self.taxable_categories),
            "tolerance": tol,
            "straightThroughLimit": str(self.stp_limit),
            "approvalBands": [
                {"upTo": str(b.up_to) if b.up_to is not None else None, "roles": list(b.roles)} for b in self.bands
            ],
            "bankChangeApprovers": list(self.bank_change_roles),
            "straightThroughRequires": [
                "a known, active vendor",
                "a PO, receipt and invoice that agree within tolerance",
                "remittance details that match the vendor master",
                "no duplicate and no suspicious instructions in the document",
                f"a total at or under {self.stp_limit}",
            ],
        }


DEFAULT_POLICY = Policy()


def policy_for(stp_limit: Decimal) -> Policy:
    return DEFAULT_POLICY if stp_limit == DEFAULT_POLICY.stp_limit else Policy(stp_limit=stp_limit)
