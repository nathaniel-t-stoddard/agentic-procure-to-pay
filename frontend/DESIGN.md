# Design: carbon-copy remittance

Accounts payable lives on paper that has been stamped, initialled and filed: remittance advices, the
blue carbon of a multipart form, a "PAID" stamp at an angle. The app borrows that vocabulary, so a
clerk reads state the way they would on a desk: by the ink.

## Palette

| Token  | Hex       | Role                                                                 |
| ------ | --------- | -------------------------------------------------------------------- |
| paper  | `#e7ebf1` | page background, the cool grey of carbonless copy paper              |
| sheet  | `#ffffff` | cards, panels, the document itself                                   |
| ink    | `#141b2d` | text                                                                 |
| rule   | `#c8cfdb` | hairlines and table rules                                            |
| carbon | `#2a4a96` | in progress with people: awaiting approval, approved, posting; links |
| paid   | `#1d6b4c` | posted; the approve button                                           |
| hold   | `#8f5b00` | exceptions, holds, needs entry, low confidence                       |
| stop   | `#ad2f29` | rejected, failed, planted instructions                               |
| muted  | `#5d6678` | machine states (received, reading, matching), secondary text         |

Every status maps to exactly one ink (`STATUS_INK` in `lib/format.ts`); chips use a wash of the same
ink. Stop ink is reserved for the two terminal failures and for text that tried to instruct the agent,
so red on a page always means "this is not getting paid".

## Type

Public Sans (the US government's open typeface, designed for forms) at 400 to 800, one family
throughout. Amounts and counts use tabular figures (`num`). The invoice total is the largest thing on an
invoice page.

## The one bold element

The status **stamp**: a double-ruled box rotated −2.5°, in the status's ink, once per invoice page, with
the next role as a smaller second line. It animates in only when the
status changes after an action, and not at all under `prefers-reduced-motion`. Everything else is quiet:
square-ish corners (2px), no shadows on cards, hairline rules.

## Layout

- **Board:** columns in workflow order, each with a one-line explanation of what waiting there means, a
  count, and the money in it. Cards say who acts next.
- **Invoice:** the PDF as received on the left (sticky from `lg`), the decision on the right, first. Below
  it the agent's suggestion and its tool trace, extracted fields with per-field confidence, the match
  table, then history. A reviewer can check every number against the page without scrolling it away.
- **Narrow screens:** one column, decision first, document after.

## Copy

Plain verbs named for what happens: "Verify the bank change", "Reject as a duplicate", "Approve". Buttons
are the resolution's name, so the audit log reads the same words. Errors say what the server refused and
which role can do it ("This step needs the controller role. Switch persona to decide it."). Vendor text
is always labelled as vendor text, untrusted.
