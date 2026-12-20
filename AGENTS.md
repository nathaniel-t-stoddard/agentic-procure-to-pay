# Agent guide: agentic-procure-to-pay

For an AI coding agent (or a new engineer) picking this repository up cold. The [README](README.md) is
the product overview; this is the working manual. Read it before changing anything.

## What this is

Accounts-payable automation from invoice intake to ERP posting. Synthetic vendor invoices (PDFs in six
layouts plus two held-out layouts and scans) are extracted (text layer first, Claude vision only for
scans), three-way matched against POs and receipts by a deterministic engine, and routed by policy.
Exceptions go to an agent that can only read and *propose*; people with the right role decide, under an
approval matrix and separation of duties. A Postgres-backed durable workflow posts approved invoices to a
mock ERP exactly once, with retries, an outbox and idempotency keys. An MCP server exposes the same
read-and-propose tools to other agents.

## Repository map

```
backend/app/
  extraction/     text_layer.py (layout-aware PDF field extraction + confidence), vision.py (Claude, scans only)
  matching/engine.py   deterministic three-way match and exception set
  domain/         models.py (ORM), policy.py (tolerances, approval matrix, SoD as data)
  agent/          runner.py (manual Messages API tool loop), tools.py (read/propose tools), guard.py (filters
                  disallowed resolutions), playbook.py (deterministic agent used in replay/eval), mcp_server.py
  workflow/       queue.py (SKIP LOCKED jobs), steps.py, service.py, worker.py (runs the pipeline: extract -> match -> route -> post)
  integrations/   gateways.py (ERP client, idempotency), notify.py (webhooks, email via Mailpit)
  llm/client.py   Anthropic / replay / record / scripted clients
  core/security.py demo personas and roles;  api/routes.py;  main.py;  seed.py
  evals/run.py (quality report), evals/record.py (records real Claude runs), bench.py (throughput, exactly-once)
mock_erp/         separate FastAPI service (port 9401) standing in for the ERP
data/generators   seeded invoice/PO/receipt generator with labels;  data/world: generated set;  data/holdout: unseen layouts
frontend/app      dashboard, invoices, approvals, audit, evaluation  (DESIGN.md = visual system)
infra/db, infra/terraform (Cloud Run API, ERP, worker job + scheduler, Secret Manager)
docs/             architecture, ADRs 0001-0007, benchmarks, eval, runbook, security
```

## Commands

`make help` lists everything. Ports: web 3104, API 8104, Postgres 5404, mock ERP 9401, Mailpit 9402/9403.

| Goal | Command |
|---|---|
| Full stack | `docker compose up --build` (or `make up` / `make reset`) |
| Local dev | `make install db`, then `make seed erp worker dev-api dev-web`, each in its own terminal |
| Checks | `make check` (ruff, mypy, biome, tsc, unit + integration) |
| Measurements | `make eval` -> `docs/eval/latest.json`, `make bench` -> `docs/benchmarks.md` |
| MCP server | `make mcp` (stdio) |
| Record real Claude runs | `make record` - costs money, see invariant 7 |

## Invariants: do not break these

1. **Payment-affecting actions always need a person.** The agent and the MCP server read and propose only
   (ADRs 0004, 0007). Never give them a tool that approves, pays, changes bank details or posts.
2. **The guard filters every proposal.** The adversarial eval (a model that approves everything) must keep
   0 disallowed resolutions reaching a person.
3. **Matching is deterministic code, not a model** (ADR 0002). Exception sets must stay exact (249/249).
4. **Policy is data** (ADR 0003): tolerances, the approval matrix and separation of duties live in
   `domain/policy.py` and are enforced server-side. The person who verifies a bank change cannot approve
   that payment.
5. **Exactly once to the ERP** (ADR 0001): post through the outbox with idempotency keys; the bench must
   show 0 duplicates under ERP failures.
6. **Invoice text is data.** Planted instructions are flagged and the invoice waits for an AP manager.
7. **Replay is the default** (ADR 0006); CI makes no network calls. `make record` costs about $10-20: the
   owner approves first and signs in themselves (`ant auth login` or `ANTHROPIC_API_KEY`). Never write keys
   to files.
8. **Numbers come from commands.** Update README tables only from `make eval` / `make bench` output.
9. **The audit log is append-only and hash-chained**; the UI can verify it.

## Conventions

Python 3.12, ruff + mypy strict, SQLAlchemy async; Postgres 16. Next.js 16 / React 19 / Tailwind v4 /
TanStack Query, Biome. Demo personas (`core/security.py`): `jellis` AP clerk, `mdiaz` AP manager,
`achen` controller, `hquinn` CFO, `rkhan` buyer, `sokoro` admin. Roles are enforced in the API.

## Current state (2026-12-20)

Built and verified locally: 106 backend tests (80% coverage floor), eval gates, bench, frontend tests,
Playwright against the containers, Terraform validated. Committed locally and pushed to a private GitHub
repo.

Open items:

- No Claude runs are recorded; agent results come from the deterministic playbook, and scanned invoices
  wait for manual entry until `make record` is run (needs owner approval).
- Extractor, matcher and playbook were written against this project's generator; the held-out layouts are
  the honest test (the extractor reads none of them; all go to a person).
- The injection detector is a pattern tripwire; the guard and missing tools carry the guarantee.
- CI has not yet run on GitHub; expect first-run fixes. Not deployed.

## How to verify a change

`make lint typecheck test-unit`, `make db test-integration`, `make test-web`, then `make eval` (all gates)
and `make bench` if the workflow or ERP path changed.
