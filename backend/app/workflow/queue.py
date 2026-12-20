"""A durable job queue and a transactional outbox, both plain Postgres tables.

Jobs:
* ``enqueue`` is idempotent by key (``ON CONFLICT DO NOTHING``), so a step that is scheduled twice - by a
  retried request, a re-delivered event, two workers racing - runs once.
* ``claim`` takes ready jobs with ``FOR UPDATE SKIP LOCKED``: concurrent workers never block on or double-take a
  row. A claimed job carries a lease; if the worker dies, the lease expires and another worker reclaims it.
* ``fail`` retries with exponential backoff and jitter, then parks the job as ``dead`` for a person to look at.

Outbox: notifications are written in the same transaction as the state change they announce, then delivered
by the worker. If the transaction rolls back, nothing is sent; if delivery fails, it is retried.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass
class Job:
    id: int
    kind: str
    invoice_id: str | None
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    idempotency_key: str


async def enqueue(
    conn: AsyncConnection,
    kind: str,
    invoice_id: str | None,
    key: str,
    payload: dict[str, Any] | None = None,
    delay_s: float = 0,
    max_attempts: int = 5,
) -> bool:
    """Schedule a job; returns False if a job with this key already exists."""
    row = await conn.execute(
        text("""INSERT INTO jobs (kind, invoice_id, payload, idempotency_key, run_after, max_attempts)
                VALUES (:kind, :invoice, CAST(:payload AS jsonb), :key,
                        now() + make_interval(secs => :delay), :max)
                ON CONFLICT (idempotency_key) DO NOTHING RETURNING id"""),
        {
            "kind": kind,
            "invoice": invoice_id,
            "payload": json.dumps(payload or {}),
            "key": key,
            "delay": delay_s,
            "max": max_attempts,
        },
    )
    return row.first() is not None


async def claim(conn: AsyncConnection, worker: str, limit: int, lease_s: int) -> list[Job]:
    rows = await conn.execute(
        text("""UPDATE jobs SET status = 'running', locked_by = :worker, attempts = attempts + 1,
                       locked_until = now() + make_interval(secs => :lease), started_at = coalesce(started_at, now())
                WHERE id IN (
                    SELECT id FROM jobs
                    WHERE (status = 'queued' AND run_after <= now())
                       OR (status = 'running' AND locked_until < now())
                    ORDER BY run_after, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT :limit)
                RETURNING id, kind, invoice_id, payload, attempts, max_attempts, idempotency_key"""),
        {"worker": worker, "lease": lease_s, "limit": limit},
    )
    return [Job(r.id, r.kind, r.invoice_id, r.payload, r.attempts, r.max_attempts, r.idempotency_key) for r in rows]


async def complete(conn: AsyncConnection, job_id: int, worker: str) -> bool:
    """Mark done - only if this worker still holds the lease (a reclaimed job's late finisher is ignored)."""
    row = await conn.execute(
        text("""UPDATE jobs SET status = 'succeeded', finished_at = now(), locked_until = NULL, last_error = NULL
                WHERE id = :id AND locked_by = :worker AND status = 'running' RETURNING id"""),
        {"id": job_id, "worker": worker},
    )
    return row.first() is not None


def backoff_s(attempt: int, base: float, rng: random.Random | None = None) -> float:
    """Exponential backoff with full jitter, capped at 5 minutes."""
    cap = min(300.0, base * 2 ** (attempt - 1))
    return (rng or random).uniform(cap / 2, cap)


async def fail(conn: AsyncConnection, job: Job, worker: str, error: str, *, retryable: bool, base_s: float) -> str:
    dead = not retryable or job.attempts >= job.max_attempts
    status = "dead" if dead else "queued"
    await conn.execute(
        text("""UPDATE jobs SET status = :status, last_error = :error, locked_by = NULL, locked_until = NULL,
                       run_after = now() + make_interval(secs => :delay),
                       finished_at = CASE WHEN :status = 'dead' THEN now() ELSE NULL END
                WHERE id = :id AND locked_by = :worker"""),
        {
            "status": status,
            "error": error[:2000],
            "delay": 0 if dead else backoff_s(job.attempts, base_s),
            "id": job.id,
            "worker": worker,
        },
    )
    return status


async def notify(conn: AsyncConnection, topic: str, invoice_id: str | None, payload: dict[str, Any]) -> None:
    await conn.execute(
        text("INSERT INTO outbox (topic, invoice_id, payload) VALUES (:topic, :invoice, CAST(:payload AS jsonb))"),
        {"topic": topic, "invoice": invoice_id, "payload": json.dumps(payload, default=str)},
    )


@dataclass
class OutboxItem:
    id: int
    topic: str
    invoice_id: str | None
    payload: dict[str, Any]
    attempts: int


async def claim_outbox(conn: AsyncConnection, limit: int) -> list[OutboxItem]:
    """Lock pending messages for this transaction; the caller delivers and marks them before committing."""
    rows = await conn.execute(
        text("""SELECT id, topic, invoice_id, payload, attempts FROM outbox
                WHERE status = 'pending' AND available_at <= now()
                ORDER BY id FOR UPDATE SKIP LOCKED LIMIT :limit"""),
        {"limit": limit},
    )
    return [OutboxItem(r.id, r.topic, r.invoice_id, r.payload, r.attempts) for r in rows]


async def mark_outbox(
    conn: AsyncConnection, item: OutboxItem, error: str | None, base_s: float, max_attempts: int = 8
) -> None:
    if error is None:
        await conn.execute(
            text(
                "UPDATE outbox SET status = 'sent', sent_at = now(), attempts = attempts + 1, "
                "last_error = NULL WHERE id = :id"
            ),
            {"id": item.id},
        )
        return
    attempts = item.attempts + 1
    await conn.execute(
        text("""UPDATE outbox SET attempts = :attempts, last_error = :error,
                       status = CASE WHEN CAST(:attempts AS integer) >= :max THEN 'dead' ELSE 'pending' END,
                       available_at = now() + make_interval(secs => :delay) WHERE id = :id"""),
        {
            "attempts": attempts,
            "error": error[:2000],
            "max": max_attempts,
            "delay": backoff_s(attempts, base_s),
            "id": item.id,
        },
    )
