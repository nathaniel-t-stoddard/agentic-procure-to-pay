"""The workflow worker: claims jobs, runs them, retries failures, and relays the outbox.

Run several copies: claims use ``FOR UPDATE SKIP LOCKED`` and leases, so workers never take the same job and
a crashed worker's jobs come back after its lease expires. SIGTERM stops claiming and lets running jobs finish.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
from typing import Any

import httpx
import structlog
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.metrics import JOBS_FINISHED, OUTBOX_SENT, QUEUE_DEPTH
from app.db.session import dispose_engine, transaction
from app.domain.policy import policy_for
from app.integrations.gateways import ErpError, ErpWriter, HttpErp
from app.integrations.notify import deliver
from app.llm.client import build_client
from app.workflow import queue
from app.workflow.steps import Deferred, Deps, StepError, run_step

log = structlog.get_logger("worker")


def build_deps(settings: Settings) -> Deps:
    writer = None
    if settings.erp_write_token.get_secret_value():
        writer = ErpWriter(settings.erp_url, settings.erp_write_token.get_secret_value(), settings.erp_timeout_s)
    return Deps(
        settings=settings,
        policy=policy_for(settings.stp_limit),
        erp=HttpErp(settings.erp_url, settings.erp_read_token.get_secret_value(), settings.erp_timeout_s),
        writer=writer,
        llm=build_client(
            settings.llm_mode,
            model=settings.llm_model,
            effort=settings.llm_effort,
            max_tokens=settings.llm_max_tokens,
            fixtures_dir=settings.llm_fixtures_dir,
        ),
    )


class Worker:
    def __init__(self, settings: Settings, deps: Deps, name: str | None = None) -> None:
        self.settings, self.deps = settings, deps
        self.name = name or f"{socket.gethostname()}-{os.getpid()}"
        self.stopping = asyncio.Event()

    async def run_one(self) -> bool:
        """Claim and run at most one job. Returns False when nothing was ready."""
        async with transaction() as conn:
            jobs = await queue.claim(conn, self.name, 1, self.settings.job_lease_s)
        if not jobs:
            return False
        job = jobs[0]
        log_ = log.bind(job=job.id, kind=job.kind, invoice=job.invoice_id, attempt=job.attempts)
        if job.attempts > job.max_attempts:
            async with transaction() as conn:
                await queue.fail(
                    conn,
                    job,
                    self.name,
                    "lease expired too many times",
                    retryable=False,
                    base_s=self.settings.retry_base_s,
                )
            JOBS_FINISHED.labels(job.kind, "dead").inc()
            return True
        try:
            await run_step(job, self.deps)
        except Deferred as d:
            async with transaction() as conn:
                await conn.execute(
                    text("""UPDATE jobs SET status = 'queued', attempts = attempts - 1,
                                           locked_by = NULL, locked_until = NULL,
                                           run_after = now() + make_interval(secs => :s)
                                           WHERE id = :id AND locked_by = :w"""),
                    {"s": d.seconds, "id": job.id, "w": self.name},
                )
            return True
        except (StepError, ErpError) as exc:
            retryable = exc.retryable
            error = str(exc)
        except Exception as exc:  # an unexpected bug: retry, then park for a person
            log_.exception("step_crashed")
            retryable, error = True, f"{type(exc).__name__}: {exc}"
        else:
            async with transaction() as conn:
                await queue.complete(conn, job.id, self.name)
            JOBS_FINISHED.labels(job.kind, "succeeded").inc()
            return True
        async with transaction() as conn:
            status = await queue.fail(
                conn, job, self.name, error, retryable=retryable, base_s=self.settings.retry_base_s
            )
        log_.warning("step_failed", error=error, next=status)
        JOBS_FINISHED.labels(job.kind, status).inc()
        return True

    async def job_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                busy = await self.run_one()
            except Exception:
                log.exception("job_loop_error")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.stopping.wait(), self.settings.worker_poll_s)

    async def relay_once(self, http: httpx.AsyncClient) -> int:
        async with transaction() as conn:
            items = await queue.claim_outbox(conn, 20)
            for item in items:
                try:
                    await deliver(self.settings, http, item.id, item.topic, item.invoice_id, item.payload)
                    error = None
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                await queue.mark_outbox(conn, item, error, self.settings.retry_base_s)
                OUTBOX_SENT.labels(item.topic, "ok" if error is None else "error").inc()
        return len(items)

    async def outbox_loop(self) -> None:
        async with httpx.AsyncClient(timeout=5.0) as http:
            while not self.stopping.is_set():
                try:
                    sent = await self.relay_once(http)
                    await self.sample_depth()
                except Exception:
                    log.exception("outbox_loop_error")
                    sent = 0
                if not sent:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self.stopping.wait(), 1.0)

    async def sample_depth(self) -> None:
        async with transaction() as conn:
            for row in await conn.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status")):
                QUEUE_DEPTH.labels(row.status).set(row.n)

    async def run(self) -> None:
        tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(self.job_loop()) for _ in range(self.settings.worker_concurrency)
        ]
        tasks.append(asyncio.create_task(self.outbox_loop()))
        log.info(
            "worker_started",
            name=self.name,
            concurrency=self.settings.worker_concurrency,
            llm_mode=self.settings.llm_mode,
            agent_mode=self.settings.agent_mode,
            can_write_erp=self.deps.writer is not None,
        )
        await self.stopping.wait()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def drain(self, max_seconds: float) -> int:
        """Run until no job is ready and the outbox is empty, then return (for a scheduled Cloud Run job).

        Jobs waiting on a retry backoff are left for the next run. Returns how many jobs ran."""
        ran = 0
        deadline = asyncio.get_running_loop().time() + max_seconds
        async with httpx.AsyncClient(timeout=5.0) as http:
            while asyncio.get_running_loop().time() < deadline and not self.stopping.is_set():
                busy = await self.run_one()
                ran += busy
                sent = await self.relay_once(http)
                if not busy and not sent:
                    break
        log.info("worker_drained", name=self.name, jobs=ran)
        return ran


async def amain(once: bool = False) -> None:
    settings = get_settings()
    settings.require_private_secrets("erp_read_token", "erp_write_token")
    configure_logging(settings.log_level, json_logs=settings.environment != "local")
    if os.environ.get("METRICS_PORT"):
        from prometheus_client import start_http_server

        start_http_server(int(os.environ["METRICS_PORT"]))
    worker = Worker(settings, build_deps(settings))
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, worker.stopping.set)
    try:
        if once:
            await worker.drain(max_seconds=float(os.environ.get("DRAIN_MAX_SECONDS", "840")))
        else:
            await worker.run()
    finally:
        await dispose_engine()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Workflow worker: extract, match, agent, post, outbox")
    parser.add_argument("--once", action="store_true", help="drain what is ready, then exit (scheduled job)")
    asyncio.run(amain(parser.parse_args().once))


if __name__ == "__main__":
    main()
