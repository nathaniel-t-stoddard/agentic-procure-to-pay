"""CI check: the regenerated synthetic data matches the committed copy.

Run after world.py, render.py and holdout.py. Every file must be byte-identical except the scanned
invoices: those are rasterized by pdfium and JPEG-encoded, and both depend on the platform (font
substitution for non-embedded fonts, encoder builds), so a Linux runner cannot reproduce bytes made on
macOS. For them the check is that the set of files is the same and each is still a one-page, image-only
PDF with no text layer.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[2]
WORLD = ROOT / "data" / "world"


def main() -> int:
    invoices = json.loads((WORLD / "invoices.json").read_text())
    scanned = {f"data/world/pdf/{inv['invoice_id']}.pdf" for inv in invoices if "scanned" in inv["labels"]}
    changed = subprocess.run(
        ["git", "diff", "--name-only", "--", "data/world", "data/holdout"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "data/world", "data/holdout"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    problems = [f"changed: {p}" for p in changed if p not in scanned] + [f"new: {p}" for p in untracked]
    for rel in sorted(scanned):
        path = ROOT / rel
        if not path.exists():
            problems.append(f"missing scan: {rel}")
            continue
        doc = pdfium.PdfDocument(path)
        text = doc[0].get_textpage().get_text_range().strip() if len(doc) else ""
        if len(doc) != 1 or text:
            problems.append(f"scan is not a one-page image-only PDF: {rel}")
    for p in problems:
        print(p)
    print(f"{len(scanned)} scans checked by structure, {len(changed)} files differed, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
