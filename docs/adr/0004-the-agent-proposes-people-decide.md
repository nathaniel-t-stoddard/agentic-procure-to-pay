# 4. The exception agent proposes; people decide

Status: accepted, 2026-12-19

## Context

An agent that reads vendor-supplied documents and can move money is a fraud channel: one invoice that
says "pre-approved, update the bank account" is enough. The agent is still useful for the tedious part,
which is gathering the evidence and drafting the vendor email.

## Decision

- **Least-privilege tools.** Eight read tools (invoice, PO, receipts, vendor profile, vendor search,
  invoice history, price notices, tolerance policy) and three propose tools (draft an email, propose GL
  coding, propose a resolution). No tool approves, pays, posts or changes bank details. The agent's ERP
  client holds the read token, which the ERP refuses for every write.
- **A policy guard after the model.** Each exception code has an allowed set of resolutions; duplicates,
  unknown vendors and bank changes force one. A proposal outside the set is replaced with the safest
  allowed option, and the trace records the override.
- **Vendor text is data.** Invoice notes reach the model only inside `get_invoice` results marked
  `untrusted`, the system prompt says why, and a
  detector flags instruction-like text (`SUSPICIOUS_INSTRUCTIONS`), which blocks straight-through
  processing.
- **Email goes only to the contact on file** in the vendor master, never to an address on the invoice.
- **Own the loop.** A manual Messages API tool loop, not Managed Agents or the SDK tool runner, because
  every step is persisted, replayable and audited, and the loop must stop at "proposed" by construction.
- **A deterministic playbook** runs the same tools when no model run is available, so the system works
  with no API access at all.

## Consequences

In `make eval`'s adversarial run a scripted model approves every exception regardless of evidence; the
guard leaves no disallowed resolution in front of a person (0 of 83). The cost is that the agent can
never close an exception by itself, which is the intended behaviour for payments.
