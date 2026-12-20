# 6. Replay recorded Claude runs by default

Status: accepted, 2026-12-19

## Decision

`LLM_MODE=replay` (the default, used by CI and the hosted demo) serves model responses recorded on disk,
keyed by a hash of the normalised request and a prompt version. `record` calls the API and saves
responses; `live` calls the API only. Where no recording exists, vision reads fall back to manual entry
and the agent falls back to the deterministic playbook, and the UI says which one ran.

## Consequences

- The demo and CI cost $0 and need no credentials or network.
- Until `make record` is run (it asks first; about $10 to $20 at list prices with prompt caching), every
  agent result in the app and in `make eval` comes from the playbook. The report states the mode
  (`Runs replayed from recorded Claude runs: 0/83`).
