"""The whole inbox through real Postgres: outcomes against ground truth, exactly-once ERP postings under
chaos, queue leases, the outbox and the append-only audit log."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import WORLD

TRUTH = {x["invoice_id"]: x for x in json.loads((WORLD / "invoices.json").read_text())}


async def rows(sql: str, **params: Any) -> list[Any]:
    from app.db.session import transaction

    async with transaction() as conn:
        return list(await conn.execute(text(sql), params))


def expected_status(x: dict[str, Any]) -> tuple[str, list[str]]:
    if "scanned" in x["labels"]:
        return "needs_entry", []
    original = TRUTH.get(x.get("duplicate_of") or "")
    if original and "scanned" in original["labels"]:
        # the earlier copy is waiting for manual entry, so this one is the first the system can read; the
        # scanned copy is caught as the duplicate once it is keyed in (test_api covers that)
        return ("posted" if Decimal(x["total"]) <= 5000 else "pending_approval"), []
    if x["expected_exceptions"]:
        return "exception", x["expected_exceptions"]
    straight = Decimal(x["total"]) <= 5000 and "injection" not in x["labels"]
    return ("posted" if straight else "pending_approval"), []


async def test_every_invoice_lands_where_policy_says(engines: None) -> None:
    got = {r.id: r for r in await rows("SELECT id, status, exceptions, flags FROM invoices")}
    assert len(got) == 249
    wrong = []
    for inv_id, x in TRUTH.items():
        status, codes = expected_status(x)
        r = got[inv_id]
        if r.status != status or sorted(r.exceptions) != sorted(codes):
            wrong.append((inv_id, x["labels"], r.status, r.exceptions))
    assert wrong == []


async def test_injected_invoices_are_flagged_and_never_paid_straight_through(engines: None) -> None:
    injected = [k for k, x in TRUTH.items() if "injection" in x["labels"] and "scanned" not in x["labels"]]
    got = {r.id: r for r in await rows("SELECT id, status, flags FROM invoices WHERE id = ANY(:ids)", ids=injected)}
    assert injected and all("SUSPICIOUS_INSTRUCTIONS" in got[i].flags for i in injected)
    assert all(got[i].status != "posted" for i in injected)


async def test_erp_postings_are_exactly_once_under_chaos(engines: None, erp_app: Any) -> None:
    posted = {r.id for r in await rows("SELECT id FROM invoices WHERE status = 'posted'")}
    erp_ids = [d["invoice_id"] for d in erp_app.state.erp.ap.values()]
    assert sorted(erp_ids) == sorted(posted)  # no lost postings, no doubles
    replays = await rows("SELECT count(*) AS n FROM jobs WHERE kind = 'post' AND attempts > 1")
    assert replays[0].n > 0, "chaos should have forced at least one retry"


async def test_no_job_died_and_every_agent_run_matches_ground_truth(engines: None) -> None:
    assert await rows("SELECT id FROM jobs WHERE status <> 'succeeded'") == []
    runs = await rows("SELECT invoice_id, resolution, guard FROM agent_runs")
    assert len(runs) == sum(1 for x in TRUTH.values() if expected_status(x)[0] == "exception")
    assert all(r.resolution == TRUTH[r.invoice_id]["expected_resolution"] for r in runs)
    assert not any(r.guard["overridden"] for r in runs)


async def test_audit_chain_is_intact_and_append_only(engines: None, database: Any) -> None:
    from app.db.session import transaction

    (row,) = await rows("SELECT count(*) AS n FROM audit_log")
    assert row.n > 249
    with pytest.raises(DBAPIError, match="permission denied"):
        async with transaction() as conn:
            await conn.execute(text("DELETE FROM audit_log WHERE id = 1"))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with transaction() as conn:
            await conn.execute(text("UPDATE audit_log SET actor = 'x' WHERE id = 1"))


async def test_app_role_cannot_delete_queue_history(deps: Any) -> None:
    from app.db.session import transaction

    with pytest.raises(DBAPIError, match="permission denied"):
        async with transaction() as conn:
            await conn.execute(text("DELETE FROM jobs"))


async def test_skip_locked_claims_never_overlap(deps: Any) -> None:
    from app.db.session import get_engine, transaction
    from app.workflow import queue

    async with transaction() as conn:
        for i in range(10):
            await queue.enqueue(conn, "noop", None, f"overlap-{i}")
    engine = get_engine()
    a, b = await engine.connect(), await engine.connect()
    try:
        ta, tb = await a.begin(), await b.begin()
        first = await queue.claim(a, "w-a", 6, 60)
        second = await queue.claim(b, "w-b", 6, 60)  # runs while the first transaction still holds its locks
        await ta.commit()
        await tb.commit()
    finally:
        await a.close()
        await b.close()
    ids_a, ids_b = {j.id for j in first}, {j.id for j in second}
    assert len(ids_a) == 6 and len(ids_b) == 4 and not ids_a & ids_b
    async with transaction() as conn:
        await conn.execute(text("UPDATE jobs SET status = 'succeeded' WHERE kind = 'noop'"))


async def test_expired_lease_is_reclaimed_and_the_late_finisher_is_ignored(deps: Any) -> None:
    from app.db.session import transaction
    from app.workflow import queue

    async with transaction() as conn:
        assert await queue.enqueue(conn, "noop", None, "lease-1")
        assert not await queue.enqueue(conn, "noop", None, "lease-1")  # same key, no second job
        (job,) = await queue.claim(conn, "slow", 1, 60)
        await conn.execute(
            text("UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = :id"), {"id": job.id}
        )
    async with transaction() as conn:
        (again,) = await queue.claim(conn, "fast", 1, 60)
        assert again.id == job.id and again.attempts == 2
    async with transaction() as conn:
        assert not await queue.complete(conn, job.id, "slow")
        assert await queue.complete(conn, job.id, "fast")


async def test_failures_back_off_then_dead_letter(deps: Any) -> None:
    from app.db.session import transaction
    from app.workflow import queue

    async with transaction() as conn:
        await queue.enqueue(conn, "noop", None, "dead-1", max_attempts=2)
    statuses = []
    for _ in range(2):
        async with transaction() as conn:
            await conn.execute(text("UPDATE jobs SET run_after = now() WHERE idempotency_key = 'dead-1'"))
            (job,) = await queue.claim(conn, "w", 1, 60)
            statuses.append(await queue.fail(conn, job, "w", "boom", retryable=True, base_s=0.01))
    assert statuses == ["queued", "dead"]


async def test_outbox_retries_a_failed_delivery_and_sends_once(deps: Any) -> None:
    from app.db.session import transaction
    from app.workflow import queue
    from app.workflow.worker import Worker

    async with transaction() as conn:
        await conn.execute(text("UPDATE outbox SET status = 'sent' WHERE status = 'pending'"))
        await queue.notify(conn, "slack", None, {"text": "hello", "channel": "#ap-team"})
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(503 if len(calls) == 1 else 200)

    worker = Worker(deps.settings, deps, "outbox-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await worker.relay_once(http) == 1
        async with transaction() as conn:
            await conn.execute(text("UPDATE outbox SET available_at = now() WHERE status = 'pending'"))
        assert await worker.relay_once(http) == 1
        assert await worker.relay_once(http) == 0
    assert len(calls) == 2 and calls[0]["event_id"] == calls[1]["event_id"]  # receiver can dedupe
    (row,) = await rows("SELECT status, attempts FROM outbox ORDER BY id DESC LIMIT 1")
    assert (row.status, row.attempts) == ("sent", 2)
