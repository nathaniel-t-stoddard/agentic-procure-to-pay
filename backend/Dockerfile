# syntax=docker/dockerfile:1.7
# One backend image for every Python process: API, workflow worker, mock ERP, MCP server, migrations,
# seeder and evals. Built from the repository root because it needs data/world (the synthetic inbox and
# ERP) as well as the code. The PDF generators (reportlab) are not installed: the data is committed.

FROM ghcr.io/astral-sh/uv:0.13.15 AS uv

FROM python:3.12-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/
COPY mock_erp/pyproject.toml mock_erp/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --all-packages
COPY backend backend
COPY mock_erp mock_erp
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --all-packages \
 && find /app -name tests -type d -prune -exec rm -rf {} +
COPY data/world data/world
# The committed evaluation report, so the Evaluation page works in a deployed image.
COPY docs/eval/latest.json docs/eval/latest.json

FROM python:3.12-slim
# Pick up Debian security fixes released after the base image was built.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app && mkdir -p /app && chown app:app /app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)" || exit 1
CMD ["uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
