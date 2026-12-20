"""Load the synthetic inbox: every invoice PDF becomes a document, an invoice row and an extraction job.

Idempotent: invoices are keyed by id, document bytes by content hash and jobs by idempotency key, so
running it twice adds nothing. Ground truth (labels, expected outcomes) stays in
``data/world/invoices.json`` for the evals and is never written to the database the app reads.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import get_settings
from app.db.session import audit, dispose_engine, transaction
from app.extraction.text_layer import has_text_layer
from app.workflow.queue import enqueue


async def add_document(
    conn: AsyncConnection, pdf: bytes, filename: str, invoice_id: str, received_on: date, source: str
) -> bool:
    digest = hashlib.sha256(pdf).hexdigest()
    if (await conn.execute(text("SELECT 1 FROM invoices WHERE id = :id"), {"id": invoice_id})).first():
        return False
    # The same file can arrive twice (a vendor re-sends it). Store the bytes once; each arrival is its own
    # invoice, and the matcher decides whether it is a duplicate.
    existing = (await conn.execute(text("SELECT id FROM documents WHERE sha256 = :h"), {"h": digest})).first()
    if existing is not None:
        doc_id = existing.id
    else:
        doc_id = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO documents (id, sha256, filename, size_bytes, has_text, content) "
                "VALUES (:id, :h, :name, :size, :has_text, :content)"
            ),
            {
                "id": doc_id,
                "h": digest,
                "name": filename,
                "size": len(pdf),
                "has_text": has_text_layer(pdf),
                "content": pdf,
            },
        )
    await conn.execute(
        text(
            "INSERT INTO invoices (id, document_id, source, status, received_on) "
            "VALUES (:id, :doc, :source, 'received', :on)"
        ),
        {"id": invoice_id, "doc": doc_id, "source": source, "on": received_on},
    )
    await audit(
        conn,
        "system:mailroom",
        "invoice.received",
        invoice_id,
        {"filename": filename, "sha256": digest, "sameFileAs": bool(existing)},
    )
    await enqueue(conn, "extract", invoice_id, f"extract:{invoice_id}")
    return True


async def seed(world_dir: Path, limit: int | None = None) -> int:
    invoices = json.loads((world_dir / "invoices.json").read_text())
    added = 0
    for inv in invoices[:limit]:
        pdf = (world_dir / "pdf" / f"{inv['invoice_id']}.pdf").read_bytes()
        async with transaction() as conn:
            if await add_document(
                conn, pdf, f"{inv['invoice_id']}.pdf", inv["invoice_id"], date.fromisoformat(inv["received"]), "inbox"
            ):
                added += 1
    return added


async def amain(limit: int | None) -> None:
    settings = get_settings()
    try:
        added = await seed(settings.world_dir, limit)
        print(f"seed: {added} invoice(s) added to the inbox")
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the synthetic invoice inbox")
    parser.add_argument("--limit", type=int, default=None)
    asyncio.run(amain(parser.parse_args().limit))


if __name__ == "__main__":
    main()
