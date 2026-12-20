# 3. Policy is data, and separation of duties is enforced by the server

Status: accepted, 2026-12-19

## Decision

`app/domain/policy.py` holds the tolerances, taxable categories, the straight-through limit and the
approval matrix in one versioned place. The matcher, the approval router and the agent's
`get_tolerance_policy` tool all read it, so the agent explains decisions with the engine's own numbers.

| Rule | Value |
|---|---|
| Straight-through | no exception, no flag, total ≤ $5,000 |
| Price tolerance | 2% per line, and $250 across the invoice |
| Tax tolerance | $0.02 |
| Approvals | ≤ $10k AP manager; ≤ $25k controller; above, controller then CFO |
| After an exception | a manager is always in the chain, whatever the amount |
| Bank-detail change | AP manager and controller, with a verification note (15+ characters) |

Separation of duties, checked in the API, not the UI:

- One person approves at most one step of each kind for an invoice.
- Whoever approved a bank change can't approve that invoice's payment.
- Whoever resolved an exception can't approve its payment or coding.
- Roles come from the persona's token; the UI only hides what the server would refuse.

## Consequences

Changing a threshold is a one-line, reviewable change. Integration tests cover each rule with real HTTP
calls (`backend/tests/integration/test_2_people.py`).
