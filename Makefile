# Agentic procure-to-pay: common tasks. `make help` lists them.
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV := uv run --frozen
WEB := pnpm --dir frontend

.PHONY: help
help: ## List targets
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z_-]+:.*##/ {printf "  \033[1m%-17s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- setup -----------------------------------------------------------------------------------------
.PHONY: install data
install: ## Install Python (uv workspace) and Node dependencies
	uv sync --all-packages --all-extras --frozen
	$(WEB) install --frozen-lockfile
data: ## Regenerate the synthetic world, invoice PDFs and held-out layouts (deterministic; output is committed)
	$(UV) python data/generators/world.py
	$(UV) python data/generators/render.py
	$(UV) python data/generators/holdout.py

# --- run -------------------------------------------------------------------------------------------
.PHONY: up down reset logs
up: ## Build and start the whole stack with Docker Compose
	docker compose up --build -d
	@echo "web http://localhost:3104   api http://localhost:8104/docs   erp http://localhost:9401/docs   mail http://localhost:9402"
down: ## Stop the stack (keeps volumes)
	docker compose down
reset: ## Rebuild the demo from scratch: empty database, inbox re-seeded and re-processed
	docker compose down -v
	docker compose up --build -d
logs: ## Follow logs from the running stack
	docker compose logs -f api worker erp web

.PHONY: db migrate seed erp worker dev-api dev-web mcp
db: ## Start only Postgres and Mailpit (for local development and integration tests)
	docker compose up -d db mailpit
migrate: ## Apply database migrations (as the owner role)
	cd backend && $(UV) alembic upgrade head
seed: migrate ## Load the synthetic inbox (idempotent); the worker processes it
	$(UV) p2p-seed
erp: ## Run the mock ERP on :9401
	ERP_WRITE_TOKEN=dev-erp-write-token $(UV) mock-erp
worker: ## Run the workflow worker (extract, match, agent, post, outbox)
	ERP_WRITE_TOKEN=dev-erp-write-token $(UV) p2p-worker
dev-api: ## Run the API with reload on :8104
	$(UV) uvicorn app.main:app --app-dir backend --reload --port 8104
dev-web: ## Run the web app with hot reload on :3104
	$(WEB) dev
mcp: ## Run the MCP server over stdio (read tools + guarded propose_resolution; never the ERP write token)
	$(UV) p2p-mcp

# --- quality ---------------------------------------------------------------------------------------
.PHONY: lint typecheck test test-unit test-integration test-web e2e check
lint: ## Ruff and Biome
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(WEB) lint
typecheck: ## mypy (strict) and TypeScript
	$(UV) mypy
	$(WEB) typecheck
test-unit: ## Python unit tests (no database)
	$(UV) pytest -q backend/tests/unit
test-integration: db ## Workflow, API, separation-of-duties and chaos tests against a throwaway database
	$(UV) pytest -q backend/tests/integration
test-web: ## Frontend unit tests
	$(WEB) test
test: test-unit test-integration test-web ## All unit and integration tests
e2e: ## Playwright smoke tests against a running stack (make up first)
	$(WEB) e2e
check: lint typecheck test ## Everything CI runs before building images

# --- measurements ----------------------------------------------------------------------------------
.PHONY: eval record bench secrets screenshots
eval: ## Score extraction, matching, agent, STP and guardrails against ground truth -> docs/eval/latest.json
	$(UV) p2p-eval
record: ## Record Claude runs with the live API (costs money; see docs/runbook.md for the estimate)
	@read -p "This calls the Claude API for 24 scanned invoices (vision) and about 83 exception investigations, roughly \$$10-20 at list prices with prompt caching, billed to your account. Continue? [y/N] " ok; \
	[ "$$ok" = "y" ] && LLM_MODE=record $(UV) p2p-record
bench: db ## Throughput and exactly-once benchmark under ERP failures -> docs/benchmarks.md
	$(UV) p2p-bench
secrets: ## Scan the working tree for committed secrets (gitleaks)
	gitleaks dir . --redact
screenshots: ## Capture README screenshots from a running stack (make up first)
	$(WEB) screenshots
