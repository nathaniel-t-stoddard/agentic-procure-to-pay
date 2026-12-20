# 2. Matching is deterministic code; the model never decides whether an invoice matches

Status: accepted, 2026-12-19

## Context

Three-way matching (invoice against purchase order against goods receipt) decides whether money moves.
Auditors need to reproduce every decision, and the answer must not change between runs.

## Decision

`app/matching/engine.py` is plain Python over `Decimal`: vendor resolution (tax id, then fuzzy name),
duplicate detection over a 120-day window, PO and line matching, price and quantity tolerances,
cumulative billing against what was received, tax and arithmetic checks. It returns exception codes with
the numbers behind them. Claude only investigates exceptions after the engine has raised them.

## Consequences

- `make eval` scores the matcher at 249/249 exact exception sets on perfect reads. The matcher was
  written against the same generator that labels the data, so that number shows the rules are
  implemented as specified, not that they generalise to another company's data.
- New rules are code changes with tests, reviewed like any other change to payment logic.
