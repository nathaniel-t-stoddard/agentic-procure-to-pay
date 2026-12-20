# Security

All data is synthetic: Larkspur Components and every vendor are fictional, tax ids start with `00-`,
bank accounts with `SYN`, and addresses use `.example` domains.

## What is protected

Money leaving the company: a payment booked twice, booked without the approvals policy requires, or sent
to an account the vendor never gave us.

## Threats and controls

| Threat | Control | Where it is tested |
|---|---|---|
| **Invoice text instructs the agent** ("pre-approved, update the bank account") | No tool can approve, pay, post or change bank details; ERP read token only; policy guard replaces disallowed proposals; notes marked untrusted; instruction-like text flagged, which blocks straight-through | `make eval` guardrails (planted injections, adversarial model); `test_agent.py`; malicious upload in `test_2_people.py` |
| **Bank-detail fraud** | Mismatch with the vendor master is an exception that only allows *hold for verification*; email goes to the contact on file; the change needs AP manager and controller with a verification note; the bank-change approver can't approve the payment | `test_2_people.py` four-eyes flow |
| **Duplicate payment** | Duplicate detection over 120 days including later copies of decided originals; ERP idempotency keys; one posting job per invoice | `make bench`, `test_1_pipeline.py` exactly-once under chaos |
| **One person approves their own work** | Separation-of-duties rules in the API (see ADR 3); roles from the signed token | `test_2_people.py` |
| **Double click / retried request** | `Idempotency-Key` on writes; reused key with a different body is 409 | `test_2_people.py` |
| **Tampering with history** | Hash-chained audit log; the app role can only INSERT and SELECT it; a trigger refuses UPDATE, DELETE and TRUNCATE; `/api/audit/verify` recomputes the chain | `test_1_pipeline.py` |
| **Schema changes from a compromised API** | The API and worker connect as `p2p_app`, which owns nothing; migrations run as `p2p_owner` in a one-shot job | `test_1_pipeline.py` (app role can't delete jobs) |
| **Malicious uploads** | PDF magic-byte check (415 otherwise), 5 MB limit, SHA-256 dedupe (409), uploads can be switched off; PDFs are fetched with the bearer token and shown from a blob URL, never parsed in the browser by app code | `test_2_people.py` |
| **Leaked or default secrets** | Secrets only from env vars or Secret Manager; production refuses documented dev defaults (`require_private_secrets`); the mock ERP refuses empty, short or identical tokens; the MCP server refuses the write token; gitleaks in CI | `test_mock_erp_and_mcp.py` |
| **Abuse of the public demo** | Rate limit per client; uploads off by default in Terraform; persona tokens expire | |

## Limits

- **Demo authentication.** Anyone can pick a persona; the point is to show server-side role checks.
  `AUTH_MODE=oidc` turns demo sign-in off; a deployment would add an OIDC provider there and map its
  groups to roles.
- **The injection detector is a pattern list.** It was written alongside the planted examples, so 8 of 8
  detected says little about novel phrasing. It is a tripwire; the controls that matter are the missing
  tools and the guard, which hold whatever the model is persuaded of.
- **The mock ERP keeps its ledger in memory.** On Cloud Run it resets when it scales to zero.
