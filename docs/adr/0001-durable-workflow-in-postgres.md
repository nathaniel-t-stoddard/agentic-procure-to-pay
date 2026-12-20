# 1. Run the workflow on Postgres: a SKIP LOCKED job queue, an outbox and idempotency keys

Status: accepted, 2026-12-19

## Context

Every invoice goes through extraction, matching, possibly an agent investigation, people's decisions and
finally a posting to the ERP. Steps fail: the ERP times out, a worker dies mid-step, a person clicks
twice. The one thing that must never happen is a payment booked twice or lost. The usual answers are a
workflow engine (Temporal), a broker plus task queue (Celery, SQS), or the database the system already
has.

## Decision

The workflow lives in the same Postgres as the invoices:

- **Jobs table, claimed with `FOR UPDATE SKIP LOCKED`** and a lease (`locked_until`). Each job has a
  dedupe key (`extract:INV-0042`), so enqueueing twice is a no-op. Failures back off exponentially and
  dead-letter after `JOB_MAX_ATTEMPTS`; an expired lease lets another worker take over, and a late
  finisher whose lease was reclaimed is ignored.
- **State changes and the next job commit in one transaction**, so the queue can never disagree with the
  invoice.
- **Transactional outbox** for email and Slack: messages are inserted with the state change and relayed
  afterwards, with a stable `event_id` the receiver can dedupe on.
- **ERP postings carry an idempotency key** (`post:INV-0042`). The mock ERP returns the original document
  for a repeated key and 409s a reused key with a different body.
- **API writes take an `Idempotency-Key` header**; the stored response is replayed for a retry.

## Consequences

- One moving part fewer than a broker or a workflow engine, and exactly-once posting comes from the same
  transactions as the data. `make bench` posts every eligible invoice exactly once with the mock ERP
  failing 10% of requests, half of them after committing.
- Throughput is bounded by Postgres; at this volume (tens of invoices per second on a laptop) that is far
  from a limit. A system with long timers, sagas across services or millions of steps a day should use a
  workflow engine; the step functions here would move over unchanged.
