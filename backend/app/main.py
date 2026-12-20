from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.routes import api, auth, ops
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.metrics import HTTP_REQUESTS
from app.db.session import dispose_engine, transaction

log = structlog.get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.environment != "local")
    log.info("startup", llm_mode=settings.llm_mode, agent_mode=settings.agent_mode, stp_limit=str(settings.stp_limit))
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    settings.require_private_secrets("jwt_secret")
    if settings.erp_write_token.get_secret_value():
        # The API never posts to the ERP; only the worker does. Refuse a misconfigured deployment.
        raise RuntimeError("The API must not be given ERP_WRITE_TOKEN")
    app = FastAPI(
        title="Agentic Procure-to-Pay API",
        version="1.0.0",
        description="Invoice intake, extraction, three-way match, an exception agent that proposes and never "
        "decides, approvals with separation of duties, and a tamper-evident audit log.",
        lifespan=lifespan,
    )
    hits: dict[str, deque[float]] = defaultdict(deque)

    @app.middleware("http")
    async def observe(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        structlog.contextvars.bind_contextvars(request_id=request_id)
        if request.method != "OPTIONS" and request.url.path.startswith("/api/"):
            client = request.client.host if request.client else "unknown"
            now = time.monotonic()
            window = hits[client]
            while window and now - window[0] > 60:
                window.popleft()
            if len(window) >= settings.rate_limit_per_minute:
                return JSONResponse({"detail": "Too many requests"}, status_code=429, headers={"retry-after": "60"})
            window.append(now)
            if len(hits) > 10_000:
                for key in [k for k, w in hits.items() if not w or now - w[-1] > 60]:
                    del hits[key]
        response = await call_next(request)
        route = request.scope.get("route")
        HTTP_REQUESTS.labels(request.method, getattr(route, "path", "unmatched"), response.status_code).inc()
        response.headers["x-request-id"] = request_id
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["referrer-policy"] = "no-referrer"
        if not request.url.path.endswith("/document"):
            response.headers["x-frame-options"] = "DENY"
        structlog.contextvars.clear_contextvars()
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    )

    @app.exception_handler(RequestValidationError)
    async def request_invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {
                "detail": "Request validation failed",
                "errors": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()],
            },
            status_code=422,
        )

    @app.get("/health", tags=["ops"])
    async def health() -> JSONResponse:
        try:
            async with transaction() as conn:
                await conn.execute(text("SELECT 1 FROM invoices LIMIT 1"))
        except (DBAPIError, OSError) as exc:
            log.warning("health_db_unreachable", error=type(exc).__name__)
            return JSONResponse({"status": "unavailable", "database": "unreachable"}, status_code=503)
        return JSONResponse({"status": "ok", "llmMode": settings.llm_mode, "agentMode": settings.agent_mode})

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for router in (auth, api, ops):
        app.include_router(router)
    return app


app = create_app()
