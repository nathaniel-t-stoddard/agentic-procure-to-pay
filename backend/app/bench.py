"""``make bench``: push the whole synthetic inbox through real Postgres and the mock ERP, and measure it.

For each worker count, a throwaway database ``p2p_bench`` is created, migrated and seeded; that many
workers drain the queue in-process while the mock ERP fails a share of requests on purpose (half of those
after committing, so the response is lost). Reported: wall time, invoices per second, per-stage latency
from the jobs table, retries, and the exactly-once check (ERP postings == posted invoices, no doubles).
Writes docs/benchmarks.md and docs/eval/bench.json. Needs Postgres (``docker compose up -d db``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import REPO_ROOT

ADMIN_URL = os.environ.get("BENCH_DATABASE_ADMIN_URL", "postgresql+asyncpg://postgres:postgres@localhost:5404/postgres")
DB = "p2p_bench"
HOST = ADMIN_URL.split("@", 1)[1].rsplit("/", 1)[0]
OWNER_PW = os.environ.get("P2P_OWNER_PASSWORD", "p2p_owner")
APP_PW = os.environ.get("P2P_APP_PASSWORD", "p2p_app")
WORLD = REPO_ROOT / "data/world"


async def recreate() -> None:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
        await conn.execute(text(f"CREATE DATABASE {DB} OWNER p2p_owner"))
    await engine.dispose()
    db = create_async_engine(ADMIN_URL.rsplit("/", 1)[0] + f"/{DB}", isolation_level="AUTOCOMMIT")
    async with db.connect() as conn:
        for stmt in (
            f"REVOKE ALL ON DATABASE {DB} FROM PUBLIC",
            f"GRANT CONNECT ON DATABASE {DB} TO p2p_owner, p2p_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
            "ALTER SCHEMA public OWNER TO p2p_owner",
        ):
            await conn.execute(text(stmt))
    await db.dispose()


def configure(tmp: Path) -> None:
    os.environ.update(
        DATABASE_URL=f"postgresql+asyncpg://p2p_app:{APP_PW}@{HOST}/{DB}",
        DATABASE_OWNER_URL=f"postgresql+asyncpg://p2p_owner:{OWNER_PW}@{HOST}/{DB}",
        LLM_MODE="replay",
        LLM_FIXTURES_DIR=str(tmp),
        RETRY_BASE_S="0.05",
    )
    from app.core.config import get_settings
    from app.db.session import get_engine

    get_settings.cache_clear()
    get_engine.cache_clear()


async def one_run(workers: int, chaos: float) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.db.session import dispose_engine, transaction
    from app.domain.policy import policy_for
    from app.integrations.gateways import ErpWriter, HttpErp
    from app.llm.client import ReplayClient
    from app.seed import seed
    from app.workflow.steps import Deps
    from app.workflow.worker import Worker
    from mock_erp.main import create_app

    s = get_settings()
    erp_app = create_app(
        json.loads((WORLD / "erp.json").read_text()),
        chaos=chaos,
        read_token="dev-erp-read-token",  # noqa: S106 - in-process, throwaway
        write_token="dev-erp-write-token",  # noqa: S106
    )
    transport = httpx.ASGITransport(app=erp_app)
    deps = Deps(
        settings=s,
        policy=policy_for(s.stp_limit),
        erp=HttpErp("http://erp", "dev-erp-read-token", transport=transport),
        writer=ErpWriter("http://erp", "dev-erp-write-token", transport=transport),
        llm=ReplayClient(s.llm_fixtures_dir),
    )
    try:
        n = await seed(WORLD)
        pool = [Worker(s, deps, name=f"bench-{i}") for i in range(workers)]
        started = time.perf_counter()

        async def loop(w: Worker) -> None:
            idle = 0
            while idle < 3:
                if await w.run_one():
                    idle = 0
                    continue
                async with transaction() as conn:
                    pending = (
                        await conn.execute(text("SELECT count(*) FROM jobs WHERE status IN ('queued', 'running')"))
                    ).scalar_one()
                idle = idle + 1 if pending == 0 else 0
                await asyncio.sleep(0.02)

        await asyncio.wait_for(asyncio.gather(*(loop(w) for w in pool)), 600)
        wall = time.perf_counter() - started
        async with transaction() as conn:
            stages = [
                dict(r._mapping)
                for r in await conn.execute(
                    text("""
                SELECT kind, count(*) AS jobs,
                       round(1000 * percentile_cont(0.5) WITHIN GROUP (
                           ORDER BY extract(epoch FROM finished_at - started_at))::numeric, 1) AS p50_ms,
                       round(1000 * percentile_cont(0.95) WITHIN GROUP (
                           ORDER BY extract(epoch FROM finished_at - started_at))::numeric, 1) AS p95_ms,
                       sum(attempts - 1) AS retries, count(*) FILTER (WHERE status <> 'succeeded') AS not_succeeded
                FROM jobs GROUP BY kind ORDER BY min(id)""")
                )
            ]
            posted = {r.id for r in await conn.execute(text("SELECT id FROM invoices WHERE status = 'posted'"))}
            by_status = {
                r.status: r.n
                for r in await conn.execute(
                    text("SELECT status, count(*) AS n FROM invoices GROUP BY status ORDER BY n DESC")
                )
            }
            outbox = {
                r.status: r.n
                for r in await conn.execute(text("SELECT status, count(*) AS n FROM outbox GROUP BY status"))
            }
        erp_ids = [d["invoice_id"] for d in erp_app.state.erp.ap.values()]
        return {
            "workers": workers,
            "chaos": chaos,
            "invoices": n,
            "wallSeconds": round(wall, 2),
            "invoicesPerSecond": round(n / wall, 1),
            "stages": [{k: (float(v) if hasattr(v, "is_finite") else v) for k, v in st.items()} for st in stages],
            "byStatus": by_status,
            "outbox": outbox,
            "erpPostings": len(erp_ids),
            "postedInvoices": len(posted),
            "deadJobs": sum(int(st["not_succeeded"]) for st in stages),
            "exactlyOnce": bool(posted) and sorted(erp_ids) == sorted(posted) and len(set(erp_ids)) == len(erp_ids),
        }
    finally:
        await deps.erp.aclose()  # type: ignore[attr-defined]
        if deps.writer:
            await deps.writer.aclose()
        await dispose_engine()


def markdown(results: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    out = [
        "# Benchmarks",
        "",
        f"Generated {meta['generatedAt']} by `make bench` on {meta['machine']}, Python {meta['python']}, "
        f"Postgres in Docker. Data: {results[0]['invoices']} synthetic invoices. The mock ERP fails "
        f"{int(results[0]['chaos'] * 100)}% of requests on purpose, half of them after committing. LLM stages run "
        "in replay mode, so these numbers measure the workflow engine, not model latency.",
        "",
        "## Throughput",
        "",
        "| Workers | Wall time | Invoices/s | Posted | ERP postings | Exactly once | Retries |",
        "|---:|---:|---:|---:|---:|:--:|---:|",
    ]
    for r in results:
        retries = sum(int(s["retries"]) for s in r["stages"])
        out.append(
            f"| {r['workers']} | {r['wallSeconds']} s | {r['invoicesPerSecond']} | {r['postedInvoices']} | "
            f"{r['erpPostings']} | {'yes' if r['exactlyOnce'] else '**no**'} | {retries} |"
        )
    best = results[-1]
    out += [
        "",
        f"## Stage latency ({best['workers']} workers)",
        "",
        "| Stage | Jobs | p50 | p95 | Retries |",
        "|---|---:|---:|---:|---:|",
    ]
    for st in best["stages"]:
        out.append(f"| {st['kind']} | {st['jobs']} | {st['p50_ms']} ms | {st['p95_ms']} ms | {st['retries']} |")
    out += [
        "",
        "Outcome: " + ", ".join(f"{v} {k}" for k, v in best["byStatus"].items()) + ".",
        "",
        "Quality numbers (extraction, matching, agent, guardrails) are in [eval/latest.json](eval/latest.json); "
        "run `make eval`.",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description="Throughput and exactly-once benchmark")
    parser.add_argument("--workers", default="1,4,8")
    parser.add_argument("--chaos", type=float, default=0.10)
    args = parser.parse_args()
    tmp = Path(tempfile.gettempdir()) / "p2p-bench-fixtures"
    configure(tmp)
    backend = Path(__file__).resolve().parents[1]
    results = []
    for w in [int(x) for x in args.workers.split(",")]:
        asyncio.run(recreate())
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend, check=True, capture_output=True
        )
        r = asyncio.run(one_run(w, args.chaos))
        print(
            f"{w} workers: {r['wallSeconds']} s, {r['invoicesPerSecond']} invoices/s, exactly once: {r['exactlyOnce']}"
        )
        results.append(r)
    meta = {
        "generatedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": f"{platform.system()} {platform.machine()}",
        "python": platform.python_version(),
    }
    (REPO_ROOT / "docs/eval").mkdir(parents=True, exist_ok=True)
    (REPO_ROOT / "docs/eval/bench.json").write_text(json.dumps({**meta, "runs": results}, indent=2) + "\n")
    (REPO_ROOT / "docs/benchmarks.md").write_text(markdown(results, meta))
    asyncio.run(_drop())
    if not all(r["exactlyOnce"] and r["deadJobs"] == 0 for r in results):
        sys.exit("Exactly-once check failed, or jobs were dead-lettered")


async def _drop() -> None:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
    await engine.dispose()


if __name__ == "__main__":
    main()
