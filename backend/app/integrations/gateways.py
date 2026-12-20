"""How the backend reaches systems of record.

``ErpGateway`` is read-only on purpose: matching, the exception agent and the MCP server all hold one, and
none of them can change the ERP. Writes (posting an approved invoice, a verified bank change) go through
``ErpWriter``, which only the workflow worker constructs, with a separate token the ERP checks.

``HttpErp`` talks to the mock ERP service. ``LocalErp`` reads the same synthetic world straight from
``data/world/erp.json`` for unit tests and offline evals.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import httpx

Record = dict[str, Any]


@dataclass
class PriorInvoice:
    invoice_id: str
    invoice_number: str
    invoice_date: date
    total: Decimal
    po_number: str | None
    status: str
    billed_by_po_line: dict[int, Decimal] = field(default_factory=dict)


class ErpGateway(Protocol):
    async def get_vendor(self, vendor_id: str) -> Record | None: ...
    async def find_vendors(self, *, tax_id: str | None = None, name: str | None = None) -> list[Record]: ...
    async def get_po(self, po_number: str) -> Record | None: ...
    async def receipts_for(self, po_number: str) -> list[Record]: ...
    async def asns_for(self, po_number: str) -> list[Record]: ...
    async def price_notices(self, vendor_id: str) -> list[Record]: ...
    async def bank_history(self, vendor_id: str) -> list[Record]: ...


class InvoiceHistory(Protocol):
    async def prior_invoices(self, vendor_id: str) -> list[PriorInvoice]: ...


class ErpError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class LocalErp:
    """The synthetic ERP in memory (tests, evals). Same answers as the mock ERP service on a fresh start."""

    def __init__(self, data: Record) -> None:
        self.data = data
        self._vendors = {v["vendor_id"]: v for v in data["vendors"]}
        self._pos = {p["po_number"]: p for p in data["purchaseOrders"]}

    @classmethod
    def from_dir(cls, world_dir: Path) -> LocalErp:
        return cls(json.loads((world_dir / "erp.json").read_text()))

    async def get_vendor(self, vendor_id: str) -> Record | None:
        return self._vendors.get(vendor_id)

    async def find_vendors(self, *, tax_id: str | None = None, name: str | None = None) -> list[Record]:
        if tax_id:
            return [v for v in self._vendors.values() if v["tax_id"] == tax_id]
        return list(self._vendors.values()) if name else []

    async def get_po(self, po_number: str) -> Record | None:
        return self._pos.get(po_number)

    async def receipts_for(self, po_number: str) -> list[Record]:
        return [r for r in self.data["receipts"] if r["po_number"] == po_number]

    async def asns_for(self, po_number: str) -> list[Record]:
        return [a for a in self.data["asns"] if a["po_number"] == po_number]

    async def price_notices(self, vendor_id: str) -> list[Record]:
        return [n for n in self.data["priceNotices"] if n["vendor_id"] == vendor_id]

    async def bank_history(self, vendor_id: str) -> list[Record]:
        return [b for b in self.data["bankHistory"] if b["vendor_id"] == vendor_id]


class HttpErp:
    """Read-only client for the mock ERP service."""

    def __init__(
        self, base_url: str, token: str, timeout_s: float = 5.0, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/erp",
            timeout=timeout_s,
            headers={"authorization": f"Bearer {token}"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        for attempt in range(3):
            try:
                resp = await self._client.get(path, params=params)
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise ErpError(f"ERP unreachable: {type(exc).__name__}", retryable=True) from exc
                await asyncio.sleep(0.2 * 2**attempt)
                continue
            if resp.status_code == 404:
                return None
            if resp.status_code >= 500 and attempt < 2:
                await asyncio.sleep(0.2 * 2**attempt)
                continue
            if resp.status_code >= 400:
                raise ErpError(f"ERP {path} returned {resp.status_code}", retryable=resp.status_code >= 500)
            return resp.json()
        raise ErpError(f"ERP {path} kept failing", retryable=True)

    async def get_vendor(self, vendor_id: str) -> Record | None:
        result: Record | None = await self._get(f"/vendors/{vendor_id}")
        return result

    async def find_vendors(self, *, tax_id: str | None = None, name: str | None = None) -> list[Record]:
        params = {"tax_id": tax_id} if tax_id else {"name": name or ""}
        return list(await self._get("/vendors", params) or [])

    async def get_po(self, po_number: str) -> Record | None:
        result: Record | None = await self._get(f"/purchase-orders/{po_number}")
        return result

    async def receipts_for(self, po_number: str) -> list[Record]:
        return list(await self._get(f"/purchase-orders/{po_number}/receipts") or [])

    async def asns_for(self, po_number: str) -> list[Record]:
        return list(await self._get(f"/purchase-orders/{po_number}/asns") or [])

    async def price_notices(self, vendor_id: str) -> list[Record]:
        return list(await self._get("/price-notices", {"vendor_id": vendor_id}) or [])

    async def bank_history(self, vendor_id: str) -> list[Record]:
        return list(await self._get(f"/vendors/{vendor_id}/bank-history") or [])


class ErpWriter:
    """Write access to the ERP: only the workflow worker builds one. Every call is idempotent by key."""

    def __init__(
        self, base_url: str, token: str, timeout_s: float = 5.0, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/erp",
            timeout=timeout_s,
            headers={"authorization": f"Bearer {token}"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, body: Record, idempotency_key: str) -> Record:
        try:
            resp = await self._client.post(path, json=body, headers={"idempotency-key": idempotency_key})
        except httpx.TransportError as exc:
            # The request may or may not have reached the ERP; the idempotency key makes the retry safe.
            raise ErpError(f"ERP unreachable: {type(exc).__name__}", retryable=True) from exc
        if resp.status_code >= 500 or resp.status_code == 429:
            raise ErpError(f"ERP {path} returned {resp.status_code}", retryable=True)
        if resp.status_code >= 400:
            raise ErpError(f"ERP {path} rejected the request ({resp.status_code}): {resp.text[:300]}", retryable=False)
        result: Record = resp.json()
        return result

    async def post_invoice(self, body: Record, idempotency_key: str) -> Record:
        return await self._post("/ap-invoices", body, idempotency_key)

    async def change_bank_account(self, vendor_id: str, body: Record, idempotency_key: str) -> Record:
        return await self._post(f"/vendors/{vendor_id}/bank-account", body, idempotency_key)

    async def post_receipt(self, body: Record, idempotency_key: str) -> Record:
        return await self._post("/receipts", body, idempotency_key)


class MemoryHistory:
    """Invoices already processed, in memory (evals replay the inbox in arrival order)."""

    def __init__(self) -> None:
        self.items: dict[str, list[PriorInvoice]] = {}

    def add(self, vendor_id: str, prior: PriorInvoice) -> None:
        self.items.setdefault(vendor_id, []).append(prior)

    async def prior_invoices(self, vendor_id: str) -> list[PriorInvoice]:
        return list(self.items.get(vendor_id, []))
