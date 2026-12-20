"""Operations paths: the MCP server against the real database, the worker's scheduled drain mode and its
long-running loops, and email with no mail server configured."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.integration.test_1_pipeline import rows

pytestmark = pytest.mark.integration


async def test_mcp_server_on_the_database_guards_and_audits(deps: Any) -> None:
    from mcp import Client

    from app.agent.mcp_server import DbStore, build_server

    server = build_server(DbStore(deps.erp, deps.policy), "pytest-client")
    async with Client(server) as client:
        queue = (await client.call_tool("list_open_exceptions", {"limit": 200})).structured_content
        assert queue is not None
        items = queue["result"]
        risky = next(i for i in items if {"DUPLICATE", "BANK_DETAILS_CHANGED"} & set(i["exceptions"]))
        inv = await client.call_tool("get_invoice", {"invoice_id": risky["invoiceId"]})
        assert not inv.is_error and risky["invoiceId"] in str(inv.content)
        r = await client.call_tool(
            "propose_resolution",
            {"invoice_id": risky["invoiceId"], "resolution": "approve", "rationale": "Pay it.", "evidence": []},
        )
        out = r.structured_content
        assert out is not None and out["guard"]["overridden"] and out["guard"]["final"] != "approve"
        posted = (await rows("SELECT id FROM invoices WHERE status = 'posted' LIMIT 1"))[0].id
        refused = await client.call_tool(
            "propose_resolution",
            {"invoice_id": posted, "resolution": "approve", "rationale": "x", "evidence": []},
        )
        assert refused.is_error
    run = (await rows("SELECT mode, resolution FROM agent_runs WHERE id = :id", id=out["agentRun"]))[0]
    assert run.mode == "mcp" and run.resolution != "approve"
    actors = await rows(
        "SELECT actor FROM audit_log WHERE invoice_id = :id AND action = 'agent.proposed'", id=risky["invoiceId"]
    )
    assert "mcp:pytest-client" in {a.actor for a in actors}
    # Nothing the MCP client did changed the invoice's state: a person still decides.
    status = (await rows("SELECT status FROM invoices WHERE id = :id", id=risky["invoiceId"]))[0].status
    assert status == "exception"


async def test_drain_mode_relays_the_outbox_and_exits(deps: Any) -> None:
    from app.db.session import transaction
    from app.workflow.queue import notify
    from app.workflow.worker import Worker

    async with transaction() as conn:
        await notify(conn, "slack", None, {"text": "drain test", "channel": "#ap"})
    worker = Worker(deps.settings, deps, name="drain-test")
    ran = await asyncio.wait_for(worker.drain(max_seconds=30), 40)
    assert ran == 0  # the pipeline already finished; only the outbox had work
    left = await rows("SELECT count(*) AS n FROM outbox WHERE status = 'pending'")
    assert left[0].n == 0
    sent = await rows("SELECT status FROM outbox WHERE payload->>'text' = 'drain test'")
    assert sent[0].status == "sent"


async def test_long_running_worker_starts_and_stops_cleanly(deps: Any) -> None:
    from app.workflow.worker import Worker

    worker = Worker(deps.settings, deps, name="loop-test")
    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.5)
    worker.stopping.set()
    await asyncio.wait_for(task, 10)
    depth = await rows("SELECT count(*) AS n FROM jobs WHERE locked_by = 'loop-test' AND status = 'running'")
    assert depth[0].n == 0


async def test_email_without_a_mail_server_is_kept_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    import smtplib

    from app.core.config import get_settings
    from app.integrations.notify import _send_email

    def boom(*a: Any, **k: Any) -> None:
        raise AssertionError("must not connect")

    monkeypatch.setattr(smtplib, "SMTP", boom)
    settings = get_settings().model_copy(update={"smtp_host": ""})
    _send_email(settings, 1, {"to": "ap@vendor.example", "subject": "s", "body": "b"})
    with pytest.raises(AssertionError):
        _send_email(settings.model_copy(update={"smtp_host": "mail"}), 2, {"to": "x", "subject": "s", "body": "b"})
