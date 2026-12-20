"use client";

import { useQuery } from "@tanstack/react-query";
import { Empty, ErrorState, Loading, PageTitle, Section } from "@/components/ui/States";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { pct } from "@/lib/format";

interface Metric {
  name: string;
  value: number;
  numerator?: number;
  denominator?: number;
  gate?: number | null;
  passed?: boolean | null;
  note?: string;
  lowerIsBetter?: boolean;
}

interface EvalReport {
  generatedAt: string;
  command: string;
  dataset: string;
  llmMode: string;
  sections: {
    title: string;
    description: string;
    metrics: Metric[];
    failures?: { id: string; detail: string }[];
    notRun?: string;
  }[];
}

export default function EvaluationPage() {
  const { ready } = useAuth();
  const q = useQuery({ queryKey: ["eval"], queryFn: () => api<EvalReport>("/api/eval"), enabled: ready, retry: false });
  if (!ready || q.isLoading) return <Loading label="Loading the evaluation report" />;
  if (q.error instanceof ApiError && q.error.status === 404)
    return (
      <>
        <PageTitle title="Evaluation" />
        <Empty>
          No report yet. Run <code>make eval</code> to score extraction, matching, the agent and the guardrails against
          the synthetic ground truth.
        </Empty>
      </>
    );
  if (q.isError || !q.data) return <ErrorState error={q.error} />;
  const r = q.data;
  return (
    <>
      <PageTitle title="Evaluation">
        <p className="max-w-xl text-ink-soft text-sm">
          Scored against ground-truth labels in {r.dataset}. Generated {new Date(r.generatedAt).toLocaleString()} by{" "}
          <code>{r.command}</code>, LLM mode {r.llmMode}.
        </p>
      </PageTitle>
      <div className="grid gap-8 lg:grid-cols-2">
        {r.sections.map((s) => (
          <Section key={s.title} title={s.title}>
            <p className="mb-3 text-ink-soft text-sm">{s.description}</p>
            {s.notRun ? (
              <p className="rounded-sm border-hold border-l-4 bg-hold-wash px-3 py-2 text-sm">
                Not scored yet. {s.notRun}
              </p>
            ) : null}
            <table className="w-full text-sm">
              <tbody>
                {s.metrics.map((m) => (
                  <tr key={m.name} className="border-rule-soft border-b">
                    <td className="py-1.5 pr-3">
                      {m.name}
                      {m.note ? <span className="block text-ink-soft text-xs">{m.note}</span> : null}
                    </td>
                    <td className="num py-1.5 text-right font-bold">
                      {m.value <= 1 && m.denominator ? pct(m.value) : m.value}
                    </td>
                    <td className="num py-1.5 pl-3 text-right text-ink-soft text-xs">
                      {m.denominator !== undefined ? `${m.numerator}/${m.denominator}` : ""}
                    </td>
                    <td className="py-1.5 pl-3 text-right text-xs">
                      {m.passed === undefined || m.passed === null ? null : m.passed ? (
                        <span className="font-semibold text-paid">{gateText(m, true)}</span>
                      ) : (
                        <span className="font-semibold text-stop">{gateText(m, false)}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {s.failures?.length ? (
              <details className="mt-2 text-sm">
                <summary className="cursor-pointer text-ink-soft">{s.failures.length} misses</summary>
                <ul className="mt-1 list-disc pl-5 text-xs">
                  {s.failures.slice(0, 30).map((f) => (
                    <li key={f.id + f.detail}>
                      {f.id}: {f.detail}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </Section>
        ))}
      </div>
    </>
  );
}

/** "passes ≥ 98%" for scores, "passes: must be 0" / "must be 0" for counts of bad outcomes. */
function gateText(m: Metric, passed: boolean): string {
  const gate = m.gate ?? 0;
  if (m.lowerIsBetter) {
    const limit = gate === 0 ? "must be 0" : `must be ≤ ${pct(gate, 0)}`;
    return passed ? `passes: ${limit}` : `fails: ${limit}`;
  }
  return passed ? `passes ≥ ${pct(gate, 0)}` : `below ${pct(gate, 0)}`;
}
