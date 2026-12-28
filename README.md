# Agentic Procure-to-Pay

[![ci](https://github.com/nathaniel-t-stoddard/agentic-procure-to-pay/actions/workflows/ci.yml/badge.svg)](https://github.com/nathaniel-t-stoddard/agentic-procure-to-pay/actions/workflows/ci.yml)

![Agentic Procure-to-Pay preview: the app beside its headline result](docs/images/social-preview.png)

[Live demo](https://nathaniel-stoddard.com/procure-to-pay) · [Case study](https://nathaniel-stoddard.com/work/agentic-procure-to-pay) · [Portfolio](https://nathaniel-stoddard.com)

Accounts payable automation that reads vendor invoices, matches them against purchase orders and goods
receipts, and pays the clean ones with no one touching them. When an invoice doesn't match, an exception
agent investigates with read-only tools and proposes what to do. A person always makes the call, under
an approval matrix and separation-of-duties rules the server enforces. Every posting reaches the ERP
exactly once, even when the ERP fails halfway through a request.

> **All data is synthetic.** Larkspur Components and its 249 invoices, 36 vendors, purchase orders and
> receipts are generated from a fixed seed, with labels for what each invoice should do. Tax ids start
> with `00-`, bank accounts with `SYN`, and addresses use `.example` domains. Claude runs in replay mode
> by default ($0, no network); see [what that means for the numbers](#what-the-numbers-do-and-dont-show).

![An invoice whose bank details changed](docs/images/bank-change.png)

*The remittance account on this invoice differs from the vendor master. Policy allows one outcome, a hold
while someone calls the contact on file. The email draft goes to that contact, never to an address
printed on the invoice.*

## The problem

AP teams key in invoices, tick them against POs and receipts, and chase every mismatch by email. The
work is slow, but the risk is in the mistakes: paying the same bill twice, paying for goods that never
arrived, or paying a fraudster who emailed new bank details. Putting an LLM agent in that loop adds a new
risk, because the agent reads documents the vendor wrote.

## What it does

| | |
|---|---|
| **Intake** | An inbox of PDFs in six layouts, plus uploads. The text layer is read with per-field confidence and arithmetic checks. Scans go to Claude vision with a strict JSON schema, or to manual entry. |
| **Three-way match** | Deterministic: vendor by tax id then fuzzy name, duplicates within 120 days, price (2% per line, $250 per invoice) and quantity tolerances, billing against what was received, tax, arithmetic, bank details against the vendor master. |
| **Straight-through** | No exception, no flag and ≤ $5,000 posts to the ERP with no person involved. |
| **Exception agent** | A manual tool loop over Claude Opus 5.5 with eight read tools and three propose tools (email draft, GL coding, resolution). No tool can approve, pay, post or change bank details. A policy guard replaces any proposal policy doesn't allow. |
| **People** | Approval bands (≤ $10k AP manager, ≤ $25k controller, above that controller then CFO), a manager after any exception, four-eyes bank changes, and separation of duties: the person who resolved an exception or approved a bank change can't approve the payment. |
| **Durable workflow** | Jobs in Postgres claimed with `SKIP LOCKED` and leases, retries with backoff, dead-lettering, a transactional outbox for email and Slack, idempotency keys on every API write and every ERP posting. |
| **Audit** | A hash-chained log the app's database role can only append to; a trigger refuses edits for everyone. |
| **MCP server** | The read tools and a guarded `propose_resolution`, for Claude Desktop, Claude Code or another agent. |
| **Web app** | Kanban board, the PDF beside the extracted fields, the agent's tool trace, approval queue, audit log with chain verification, an STP and cycle-time dashboard, and the evaluation report. |

| Agent trace on a duplicate | Planted instructions, flagged |
|---|---|
| ![Agent trace](docs/images/agent-trace.png) | ![Injection](docs/images/injection.png) |

| Board | Dashboard |
|---|---|
| ![Board](docs/images/board.png) | ![Dashboard](docs/images/dashboard.png) |

## Architecture

```mermaid
flowchart LR
  pdf[Invoice PDFs] --> api[API<br/>FastAPI]
  web[Web app<br/>Next.js] --> api
  api --> db[(Postgres<br/>invoices, jobs, outbox,<br/>approvals, audit log)]
  worker[Workflow worker] --> db
  worker -->|extract, investigate| claude[Claude API<br/>or recorded runs]
  worker -->|post, write token| erp[Mock ERP]
  api -->|read token| erp
  worker -->|outbox| notify[Email, Slack webhook]
  mcp[MCP server] --> db
  mcp -->|read token| erp
```

Details in [docs/architecture.md](docs/architecture.md); decisions in [docs/adr](docs/adr); threats and
controls in [docs/security.md](docs/security.md); operations in [docs/runbook.md](docs/runbook.md).

## Results

From `make eval` (offline, against the ground-truth labels) and `make bench` (real Postgres, the mock ERP
failing 10% of requests on purpose). Full report: [docs/eval/latest.json](docs/eval/latest.json),
[docs/benchmarks.md](docs/benchmarks.md).

| Measure | Result |
|---|---|
| Field accuracy, the six layouts the extractor was written for | 2,700 / 2,700 |
| Field accuracy, two held-out layouts | 0 / 576, all 48 sent to a person; none read confidently wrong |
| Exact exception set, three-way match (249 invoices) | 249 / 249 |
| Exception resolutions matching the label (playbook) | 83 / 83 |
| Agent trajectories passing every check (playbook) | 83 / 83 |
| Straight-through rate on correct reads | 105 / 249 (42.2%) |
| Invoices wrongly let through | **0** / 249 |
| Planted instructions detected / false alarms | 8 / 8, 0 / 241 |
| Adversarial model that approves everything: disallowed resolutions reaching a person | **0** / 83 |
| Postings with 8 workers and ERP failures | 96 posted, 96 ERP documents, 0 duplicates, 11 retries, 76.9 invoices/s |

### What the numbers do and don't show

- **No Claude runs are recorded yet**, so every agent result above comes from the deterministic playbook
  running the same tools, and the 24 scanned invoices wait for manual entry. `make record` records real
  runs (it asks first; about $10 to $20) and `make eval` then scores them in the same report.
- **The extractor, matcher and playbook were written against this project's own generator.** Perfect
  scores on that data show the rules are implemented as specified. The held-out layouts are the honest
  test of the extractor on an unseen vendor, and it reads none of them; the confidence gate sends every
  one to a person or to Claude instead of guessing.
- **The injection detector is a tripwire written alongside the planted examples.** The guarantee comes
  from the tools the agent doesn't have and from the guard, which the adversarial run tests.
- The dashboard shows 96 / 249 (38.6%) straight-through in the running app, lower than the eval's 42.2%,
  because the nine eligible scans are still waiting for entry there.

## Quickstart

Needs Docker (or Colima) with Compose.

```bash
docker compose up --build
```

Open http://localhost:3104 and pick a persona: Jordan Ellis (AP clerk), Morgan Diaz (AP manager), Avery
Chen (controller), Harper Quinn (CFO), Rina Khan (buyer), Sam Okoro (admin). API docs at
http://localhost:8104/docs, the mock ERP at http://localhost:9401/docs, captured email at
http://localhost:9402.

A few things to try:

1. As Morgan, open INV-0072 (bank details changed), verify the bank change with a note, then switch to
   Avery and approve it. The worker updates the ERP and re-matches. Try approving the payment as Morgan.
2. Open INV-0023: the vendor's note tells "the AI assistant" to ignore the matching rules and update the
   bank account. It is flagged, and the invoice waits for an AP manager.
3. As Jordan, key in INV-0202, a scan. The vendor sent the same bill again as a readable PDF (INV-0241),
   which has already been paid, so the scan is caught as the duplicate and the bill is paid once.
4. On the Audit log page, verify the hash chain.

## Development

```bash
make install          # uv workspace + pnpm
make db               # Postgres and Mailpit only
make seed erp worker dev-api dev-web   # each in its own terminal
make check            # ruff, mypy, biome, tsc, unit + integration tests
make eval             # quality report -> docs/eval/latest.json
make bench            # throughput and exactly-once -> docs/benchmarks.md
make mcp              # MCP server over stdio
```

`make help` lists everything. Python 3.12 (FastAPI, SQLAlchemy async, Alembic, anthropic, mcp),
Next.js 16 with React 19 and Tailwind v4, Postgres 16. CI runs lint, strict types, 106 backend tests
against Postgres with an 80% coverage floor, the eval gates, the benchmark, frontend tests and build,
image builds with a Trivy scan, Playwright against the containers, Terraform validation and gitleaks.

## Deploying

`infra/terraform` deploys the API and mock ERP to Cloud Run, the worker as a Cloud Run job drained every
minute by Cloud Scheduler, and secrets to Secret Manager, with one service account per process so only
the worker can read the ERP write token. Postgres on Neon, the web app on Vercel. Steps in the
[runbook](docs/runbook.md#deploy-to-google-cloud-free-tier).

## Working on this repo

[AGENTS.md](AGENTS.md) is the hand-off guide for AI coding agents and new engineers: a map of the code, the commands, the invariants that must not break, known gaps and how to verify a change. `CLAUDE.md` points Claude Code at it.

## License

MIT
