"""Integration fixtures: a throwaway Postgres database with the real schema and roles, the whole synthetic
inbox pushed through four concurrent workers, and the mock ERP running in-process with chaos turned on.

Requires Postgres and Mailpit (``make db``); tests are skipped when Postgres is unreachable. Slack-style
webhooks go over real HTTP to a chaos-free copy of the mock ERP that the fixtures serve on a free local port,
so the outbox tests do not depend on a running stack.
``TEST_DATABASE_ADMIN_URL`` is a superuser connection used only to create and drop ``p2p_test``. The roles
come from infra/db/init-roles.sh.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import WORLD

ADMIN_URL = os.environ.get("TEST_DATABASE_ADMIN_URL", "postgresql+asyncpg://postgres:postgres@localhost:5404/postgres")
TEST_DB = "p2p_test"
HOST = ADMIN_URL.split("@", 1)[1].rsplit("/", 1)[0]
OWNER_PW = os.environ.get("P2P_OWNER_PASSWORD", "p2p_owner")
APP_PW = os.environ.get("P2P_APP_PASSWORD", "p2p_app")
CHAOS = 0.15
WORKERS = 4


async def _recreate_db() -> bool:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            roles = {r[0] for r in await conn.execute(text("SELECT rolname FROM pg_roles WHERE rolname LIKE 'p2p_%'"))}
            if not {"p2p_owner", "p2p_app"} <= roles:
                pytest.fail("Database roles missing: run infra/db/init-roles.sh against this server")
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
            await conn.execute(text(f"CREATE DATABASE {TEST_DB} OWNER p2p_owner"))
        db = create_async_engine(ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB}", isolation_level="AUTOCOMMIT")
        async with db.connect() as conn:
            for stmt in (
                f"REVOKE ALL ON DATABASE {TEST_DB} FROM PUBLIC",
                f"GRANT CONNECT ON DATABASE {TEST_DB} TO p2p_owner, p2p_app",
                "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
                "ALTER SCHEMA public OWNER TO p2p_owner",
            ):
                await conn.execute(text(stmt))
        await db.dispose()
        return True
    except OSError:
        return False
    finally:
        await engine.dispose()


def _clear_caches() -> None:
    from app.core.config import get_settings
    from app.db.session import get_engine

    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.fixture(scope="session")
def erp_app() -> Any:
    from mock_erp.main import create_app

    return create_app(
        json.loads((WORLD / "erp.json").read_text()),
        chaos=CHAOS,
        read_token="dev-erp-read-token",
        write_token="dev-erp-write-token",
    )


@pytest.fixture(scope="session")
def webhook_url() -> Iterator[str]:
    """Serve the mock ERP's /slack/webhook over real HTTP (the outbox uses its own HTTP client)."""
    import uvicorn

    from mock_erp.main import create_app

    app = create_app(
        json.loads((WORLD / "erp.json").read_text()),
        chaos=0.0,
        read_token="webhook-only-read-token",
        write_token="webhook-only-write-token",
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            pytest.fail("webhook receiver did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/slack/webhook"
    server.should_exit = True
    thread.join(5)


def make_deps(erp_app: Any, tmp: Path) -> Any:
    from app.core.config import get_settings
    from app.domain.policy import policy_for
    from app.integrations.gateways import ErpWriter, HttpErp
    from app.llm.client import ReplayClient
    from app.workflow.steps import Deps

    s = get_settings()
    transport = httpx.ASGITransport(app=erp_app)
    return Deps(
        settings=s,
        policy=policy_for(s.stp_limit),
        erp=HttpErp("http://erp", "dev-erp-read-token", transport=transport),
        writer=ErpWriter("http://erp", "dev-erp-write-token", transport=transport),
        llm=ReplayClient(tmp / "fixtures"),
    )


async def drain(deps: Any, workers: int = 1, timeout_s: float = 120) -> None:
    """Run workers until no job is queued or running (delayed retries included)."""
    from app.db.session import transaction
    from app.workflow.worker import Worker

    pool = [Worker(deps.settings, deps, name=f"test-{i}") for i in range(workers)]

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
            await asyncio.sleep(0.05)

    await asyncio.wait_for(asyncio.gather(*(loop(w) for w in pool)), timeout_s)


@pytest.fixture(scope="session")
def database(tmp_path_factory: pytest.TempPathFactory, erp_app: Any, webhook_url: str) -> Path:
    if not asyncio.run(_recreate_db()):
        pytest.skip("Postgres not reachable; run `docker compose up -d db`")
    tmp = tmp_path_factory.mktemp("p2p")
    os.environ.update(
        DATABASE_URL=f"postgresql+asyncpg://p2p_app:{APP_PW}@{HOST}/{TEST_DB}",
        DATABASE_OWNER_URL=f"postgresql+asyncpg://p2p_owner:{OWNER_PW}@{HOST}/{TEST_DB}",
        LLM_MODE="replay",
        LLM_FIXTURES_DIR=str(tmp / "fixtures"),
        RATE_LIMIT_PER_MINUTE="100000",
        RETRY_BASE_S="0.05",
        ENVIRONMENT="test",
        SLACK_WEBHOOK_URL=webhook_url,
    )
    _clear_caches()
    backend = Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend, check=True, capture_output=True)

    async def go() -> None:
        from app.db.session import dispose_engine
        from app.seed import seed

        try:
            assert await seed(WORLD) == 249
            deps = make_deps(erp_app, tmp)
            await drain(deps, workers=WORKERS)
        finally:
            await dispose_engine()

    asyncio.run(go())
    _clear_caches()
    return tmp


@pytest.fixture
async def engines(database: Path) -> AsyncIterator[None]:
    """Fresh engines per test: asyncpg connections can't cross the event loops pytest creates."""
    from app.db.session import dispose_engine

    _clear_caches()
    yield
    await dispose_engine()
    _clear_caches()


@pytest.fixture
def deps(engines: None, erp_app: Any, database: Path) -> Any:
    return make_deps(erp_app, database)


@pytest.fixture
async def client(engines: None) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    r = await client.post("/api/auth/token", json={"username": username})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['accessToken']}"}
