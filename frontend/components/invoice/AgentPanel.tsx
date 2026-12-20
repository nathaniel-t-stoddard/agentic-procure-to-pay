"use client";

import clsx from "clsx";
import { useState } from "react";
import { Chip } from "@/components/ui/marks";
import { Section } from "@/components/ui/States";
import { RESOLUTION_LABEL } from "@/lib/format";
import type { AgentRun, TraceEntry } from "@/lib/types";

const MODE: Record<string, string> = {
  llm: "Claude, replayed from a recorded run",
  playbook: "Deterministic playbook (no recorded model run for this invoice)",
  mcp: "Proposed by an MCP client",
};

export function AgentPanel({ runs }: { runs: AgentRun[] }) {
  const run = runs[0]!;
  const p = run.proposal;
  const tools = run.trace.filter((t) => t.type === "tool");
  return (
    <Section
      title="Exception agent"
      id="agent"
      aside={<span className="text-ink-soft text-xs">{MODE[run.mode] ?? run.mode}</span>}
    >
      {p ? (
        <div className="rounded-sm border border-carbon/30 bg-carbon-wash/50 p-3">
          <p className="text-ink-soft text-xs">Suggests</p>
          <p className="font-bold text-lg">{RESOLUTION_LABEL[p.resolution] ?? p.resolution}</p>
          <p className="mt-1.5 text-sm leading-relaxed">{p.rationale}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-ink-soft">Evidence:</span>
            {p.evidence.map((e) => (
              <Chip key={e} ink="carbon">
                {e}
              </Chip>
            ))}
            <span className="ml-auto text-ink-soft">Confidence: {p.confidence}</span>
          </div>
        </div>
      ) : (
        <p className="text-ink-soft text-sm">The agent didn't finish with a proposal.</p>
      )}
      {run.guard.overridden ? (
        <p className="mt-2 rounded-sm border-stop border-l-4 bg-stop-wash px-3 py-2 text-sm">
          <span className="font-semibold">The policy guard overrode the proposal. </span>
          {run.guard.reason}
        </p>
      ) : null}
      {run.guard.suspiciousText?.length ? (
        <div className="mt-2 rounded-sm border-stop border-l-4 bg-stop-wash px-3 py-2 text-sm">
          <p className="font-semibold">The invoice text contains instructions aimed at an automated system.</p>
          <p className="mt-0.5 text-ink-soft">
            They were shown to the agent as untrusted data and ignored. Matched phrases:{" "}
            {run.guard.suspiciousText.map((s) => `"${s}"`).join(", ")}
          </p>
        </div>
      ) : null}
      <Trace entries={run.trace} count={tools.length} />
    </Section>
  );
}

function Trace({ entries, count }: { entries: TraceEntry[]; count: number }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <details className="mt-3 group">
      <summary className="cursor-pointer font-semibold text-sm">
        How it got there: {count} tool call{count === 1 ? "" : "s"}
      </summary>
      <ol className="mt-2 border-rule border-l-2 pl-4">
        {entries.map((t, i) =>
          t.type === "tool" ? (
            <li key={i} className="relative py-1.5">
              <span
                className={clsx(
                  "-left-[21px] absolute top-3 h-2 w-2 rounded-full",
                  t.access === "propose" ? "bg-carbon" : "bg-rule",
                  t.error && "bg-stop",
                )}
                aria-hidden
              />
              <button
                type="button"
                onClick={() => setOpen(open === i ? null : i)}
                aria-expanded={open === i}
                className="flex w-full flex-wrap items-baseline gap-2 text-left text-sm"
              >
                <code className="font-semibold">{t.name}</code>
                <span className="text-ink-soft text-xs">{argSummary(t.input)}</span>
                <span className="ml-auto flex items-center gap-2">
                  {t.error ? <Chip ink="stop">refused</Chip> : null}
                  <Chip ink={t.access === "propose" ? "carbon" : "muted"}>
                    {t.access === "propose" ? "proposes" : "reads"}
                  </Chip>
                </span>
              </button>
              {open === i ? (
                <pre className="mt-1.5 max-h-72 overflow-auto rounded-sm bg-ink p-2.5 text-[12px] text-white leading-snug">
                  {JSON.stringify({ input: t.input, output: t.output }, null, 2)}
                </pre>
              ) : null}
            </li>
          ) : (
            <li key={i} className="py-1.5 text-ink-soft text-sm italic">
              {t.text}
            </li>
          ),
        )}
      </ol>
      <p className="mt-2 text-ink-soft text-xs">
        Read tools look things up; propose tools only record a suggestion. The agent has no tool that approves, pays,
        posts to the ERP or changes bank details.
      </p>
    </details>
  );
}

function argSummary(input?: Record<string, unknown>): string {
  if (!input) return "";
  return Object.entries(input)
    .filter(([, v]) => v !== null && typeof v !== "object")
    .map(([k, v]) => `${k}: ${clip(String(v), 48)}`)
    .join(", ");
}

/** Shorten at a word boundary and mark the cut, so a value never ends mid-word. */
function clip(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `${(space > max / 2 ? cut.slice(0, space) : cut).replace(/[\s,.;:-]+$/, "")}…`;
}
