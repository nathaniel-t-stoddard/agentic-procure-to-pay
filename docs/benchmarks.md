# Benchmarks

Generated 2026-12-20T14:28:52+00:00 by `make bench` on Darwin arm64, Python 3.12.4, Postgres in Docker. Data: 249 synthetic invoices. The mock ERP fails 10% of requests on purpose, half of them after committing. LLM stages run in replay mode, so these numbers measure the workflow engine, not model latency.

## Throughput

| Workers | Wall time | Invoices/s | Posted | ERP postings | Exactly once | Retries |
|---:|---:|---:|---:|---:|:--:|---:|
| 1 | 8.75 s | 28.5 | 96 | 96 | yes | 11 |
| 4 | 3.81 s | 65.3 | 96 | 96 | yes | 11 |
| 8 | 3.24 s | 76.9 | 96 | 96 | yes | 11 |

## Stage latency (8 workers)

| Stage | Jobs | p50 | p95 | Retries |
|---|---:|---:|---:|---:|
| extract | 249 | 46.5 ms | 64.6 ms | 0 |
| match | 225 | 23.7 ms | 30.3 ms | 0 |
| agent | 75 | 19.5 ms | 23.5 ms | 0 |
| post | 96 | 17.0 ms | 201.2 ms | 11 |

Outcome: 96 posted, 75 exception, 54 pending_approval, 24 needs_entry.

Quality numbers (extraction, matching, agent, guardrails) are in [eval/latest.json](eval/latest.json); run `make eval`.
