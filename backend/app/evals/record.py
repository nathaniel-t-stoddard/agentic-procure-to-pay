"""``make record``: record the Claude runs the eval and the demo replay. Live API; costs money.

Records vision extraction for every scanned invoice and an agent investigation for every exception
invoice, using the same inputs ``make eval`` scores (perfect reads, invoices in arrival order), into
backend/fixtures/llm. Runs that are already recorded are skipped, so an interrupted run resumes. Prints
the token usage and what it cost at list prices. ``--limit`` records a small sample first.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from app.agent.runner import run_agent
from app.agent.tools import AgentContext
from app.core.config import get_settings
from app.domain.policy import DEFAULT_POLICY
from app.evals.run import WORLD, matched_world
from app.extraction import vision
from app.integrations.gateways import LocalErp
from app.llm.client import LiveClient, RecordingClient, ReplayClient

CACHE_WRITE_X, CACHE_READ_X = 1.25, 0.05


class Meter:
    def __init__(self) -> None:
        self.tokens = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
        }
        self.calls = 0

    def add(self, usage: dict[str, Any] | None) -> None:
        self.calls += 1
        for k in self.tokens:
            self.tokens[k] += int((usage or {}).get(k) or 0)

    def dollars(self) -> float:
        s = get_settings()
        t = self.tokens
        per_in = s.price_input_per_mtok / 1e6
        return (
            t["input_tokens"] * per_in
            + t["cache_creation_input_tokens"] * per_in * CACHE_WRITE_X
            + t["cache_read_input_tokens"] * per_in * CACHE_READ_X
            + t["output_tokens"] * s.price_output_per_mtok / 1e6
        )


class MeteredRecorder(RecordingClient):
    """Records like RecordingClient, skips calls already on disk, and counts what the live calls cost."""

    def __init__(self, live: LiveClient, replay: ReplayClient, meter: Meter) -> None:
        super().__init__(live, replay)
        self.meter = meter

    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]:
        if self.replay.has_recording(key):
            return await self.replay.create(request, key, label)
        response = await super().create(request, key, label)
        self.meter.add(response.get("usage"))
        return response


async def record(limit: int | None) -> Meter:
    s = get_settings()
    meter = Meter()
    replay = ReplayClient(s.llm_fixtures_dir)
    client = MeteredRecorder(LiveClient(s.llm_model, s.llm_effort, s.llm_max_tokens), replay, meter)
    invoices = json.loads((WORLD / "invoices.json").read_text())
    scanned = [x for x in invoices if "scanned" in x["labels"]][:limit]
    for i, x in enumerate(scanned, 1):
        await vision.extract((WORLD / "pdf" / f"{x['invoice_id']}.pdf").read_bytes(), client, s.llm_model)
        print(f"vision {i}/{len(scanned)} {x['invoice_id']}  ${meter.dollars():.2f} so far", flush=True)
    erp = LocalErp(json.loads((WORLD / "erp.json").read_text()))
    world = await matched_world(invoices, erp)
    exceptions = [x for x in invoices if world["results"][x["invoice_id"]][1].exceptions][:limit]
    for i, x in enumerate(exceptions, 1):
        inv, result, _ = world["results"][x["invoice_id"]]
        po = await erp.get_po(result.po_number) if result.po_number else None
        ctx = AgentContext(
            x["invoice_id"], inv, result, erp, world["history"], DEFAULT_POLICY, buyer=po.get("buyer") if po else None
        )
        out = await run_agent(ctx, client, s.llm_model, max_turns=s.agent_max_turns)
        print(
            f"agent {i}/{len(exceptions)} {x['invoice_id']} -> {(out.proposal or {}).get('resolution')} "
            f"({out.mode})  ${meter.dollars():.2f} so far",
            flush=True,
        )
    return meter


def main() -> None:
    parser = argparse.ArgumentParser(description="Record Claude runs for replay (live API, billed)")
    parser.add_argument("--limit", type=int, default=None, help="record at most N of each kind")
    args = parser.parse_args()
    if os.environ.get("LLM_MODE") != "record":
        sys.exit("Set LLM_MODE=record to confirm live, billed API calls (make record asks first).")
    meter = asyncio.run(record(args.limit))
    print(f"\n{meter.calls} live calls, tokens {meter.tokens}, about ${meter.dollars():.2f} at list prices")
    print("Next: make eval  (scores the recorded runs)")


if __name__ == "__main__":
    main()
