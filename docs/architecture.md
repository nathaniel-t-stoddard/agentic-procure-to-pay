# Architecture

## Context

```mermaid
flowchart LR
  vendor[Vendors<br/>invoice PDFs] -->|inbox / upload| p2p
  subgraph p2p[Procure-to-pay system]
    web[Web app<br/>Next.js]
    api[API<br/>FastAPI]
    worker[Workflow worker]
    mcp[MCP server]
    db[(Postgres)]
  end
  ap[AP clerks, managers,<br/>controller, CFO, buyers] --> web --> api
  api --> db
  worker --> db
  mcp --> db
  worker -->|write token| erp[ERP<br/>mock, REST]
  api -->|read token| erp
  mcp -->|read token| erp
  worker -->|vision, agent| claude[Claude API<br/>or recorded runs]
  worker -->|outbox| mail[Email<br/>Mailpit locally]
  worker -->|outbox| slack[Slack-style webhook]
  client[MCP clients] --> mcp
```

## Containers

| Container | What it does | Holds |
|---|---|---|
| `web` | Kanban board, invoice review (PDF beside extracted fields), agent trace, approvals, audit log, dashboard, evaluation report | nothing; persona token in the browser |
| `api` | REST API, persona auth (JWT), role checks, separation of duties, idempotent writes, uploads | `DATABASE_URL` (app role), JWT secret, ERP **read** token |
| `worker` | Claims jobs and runs the steps below; relays the outbox | app role, ERP read **and write** tokens, Anthropic credentials in live mode |
| `erp` | Mock ERP: vendor master, POs, goods receipts, AP ledger with idempotency keys, bank-change requests that need two approvers, a Slack-style webhook sink, injectable failures | its two tokens |
| `db` | Postgres 16: invoices, documents, jobs, outbox, agent runs, approvals, decisions, hash-chained audit log | roles `p2p_owner` (schema) and `p2p_app` (runtime) |
| `mailpit` | Catches outgoing email locally | |
| `p2p-mcp` | MCP server (stdio or HTTP): read tools and a guarded `propose_resolution` | app role, ERP read token |

## An invoice's path

```mermaid
stateDiagram-v2
  [*] --> received
  received --> extracting: extract job
  extracting --> needs_entry: no text layer and no vision run,<br/>or low confidence
  needs_entry --> matching: a clerk keys it in
  extracting --> matching: match job
  matching --> posting: no exception, no flag, ≤ $5,000
  matching --> exception: exception or flag
  matching --> pending_approval: clean but over $5,000
  exception --> exception: agent job proposes a resolution
  exception --> pending_approval: a person resolves
  exception --> on_hold: wait for vendor, buyer or receipt
  exception --> rejected: duplicate, unknown vendor
  on_hold --> matching: receipt arrives / bank change approved
  pending_approval --> posting: every step in the chain approved
  pending_approval --> rejected
  posting --> posted: ERP accepts (idempotency key)
  posted --> [*]
```

Each arrow that does work is a job in the `jobs` table (`extract`, `match`, `agent`, `post`), enqueued in
the same transaction as the state change. People's decisions go through the API, which enqueues the next
job. See [ADR 1](adr/0001-durable-workflow-in-postgres.md).

## Steps

1. **Extract** (`app/extraction`). Text layer first: labels, dates in five styles, PO normalisation, line
   tables, arithmetic checks, per-field confidence. Scans go to Claude vision with a strict JSON schema
   when a recording exists (or in live mode); otherwise to manual entry.
2. **Match** (`app/matching/engine.py`). Vendor by tax id then fuzzy name; duplicates in a 120-day window
   (including a later copy of an original that was decided after it arrived); PO lookup; line matching;
   price and quantity tolerances; cumulative billing against receipts; tax on taxable categories;
   arithmetic. Bank details are compared with the vendor master.
3. **Route** (`app/workflow/service.py`). Straight through, exception, or an approval chain from the
   policy's bands; a manager is added after any exception.
4. **Investigate** (`app/agent`). The exception agent: a manual tool loop over Claude with adaptive
   thinking, or the deterministic playbook. Its proposal passes the policy guard. See
   [ADR 4](adr/0004-the-agent-proposes-people-decide.md).
5. **Decide** (API). Resolve, approve, reject, hold, receive, key in; each with an idempotency key, role
   checks and separation-of-duties checks.
6. **Post** (`app/integrations/gateways.py`). `ErpWriter` posts with `post:<invoice>` as the idempotency
   key; a lost response is retried and the ERP returns the original document.
7. **Notify**. Email and Slack messages are written to the outbox with the state change and relayed by the
   worker.

## Data model

| Table | Notes |
|---|---|
| `documents` | PDF bytes stored once per SHA-256; two arrivals of one file are two invoices |
| `invoices` | status, extraction (JSON), match result (JSON), exceptions, flags, resolution, version |
| `jobs` | kind, dedupe key, status, attempts, lease, `run_after` for backoff |
| `outbox` | topic, payload, attempts, status |
| `agent_runs` | mode (`llm`, `playbook`, `mcp`), proposal, trace, guard verdict, token usage |
| `approvals` | kind (`payment`, `coding`, `bank_change`), step, role, decided by, note |
| `audit_log` | actor, action, invoice, details, `prev_hash`, `hash`; insert-only for the app role, and a trigger refuses UPDATE, DELETE and TRUNCATE for everyone |

## Deployment

- **Local:** `docker compose up --build` runs everything with seeded data.
- **Cloud** (`infra/terraform`): Cloud Run services for the API and the mock ERP, Cloud Run jobs for seeding
  and for the worker (`p2p-worker --once`, run every minute by Cloud Scheduler), Secret Manager with one
  service account per process, so only the worker identity can read the ERP write token. The web app
  goes on Vercel and Postgres on Neon. Email is not sent from the hosted demo (`SMTP_HOST` empty): drafts
  stay in the outbox and on the invoice page.
