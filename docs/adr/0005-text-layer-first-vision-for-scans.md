# 5. Read the PDF text layer first; use Claude vision only for scans

Status: accepted, 2026-12-19

## Decision

Digital PDFs are parsed from their text layer with label heuristics, arithmetic cross-checks and per-field
confidence. A document with no text layer, or a read below `EXTRACTION_MIN_CONFIDENCE` (0.85), goes to
Claude vision with structured outputs (strict JSON schema), and the result goes through the same
cross-checks. A failed or refused read goes to manual entry.

## Consequences

- Most invoices cost nothing to read and are fully reproducible.
- The text-layer extractor was written against this project's six invoice layouts. `make eval` scores it
  separately on two held-out layouts written afterwards: it reads none of their fields and sends all 48
  to a person or the model, which is the designed failure mode (no confident wrong read), but it shows
  the heuristics do not transfer to unseen layouts. A real deployment would put more traffic through the
  model path.
