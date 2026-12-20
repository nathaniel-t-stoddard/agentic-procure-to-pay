"use client";

import { useQuery } from "@tanstack/react-query";
import { ErrorState, Loading, PageTitle, Section } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { EXCEPTION_LABEL, pct, ROLE_LABEL, STATUS_LABEL, seconds, usdCompact } from "@/lib/format";
import type { Dashboard, Role, Status } from "@/lib/types";

const FLOW: Status[] = ["posted", "pending_approval", "exception", "on_hold", "needs_entry", "rejected"];
const FLOW_COLOR: Partial<Record<Status, string>> = {
  posted: "var(--color-paid)",
  pending_approval: "var(--color-carbon)",
  exception: "var(--color-hold)",
  on_hold: "#c49a4a",
  needs_entry: "#d8c08e",
  rejected: "var(--color-stop)",
};

export default function DashboardPage() {
  const { ready, username } = useAuth();
  const q = useQuery({
    queryKey: ["dashboard", username],
    queryFn: () => api<Dashboard>("/api/dashboard"),
    enabled: ready,
    refetchInterval: 10_000,
  });
  if (!ready || q.isLoading) return <Loading label="Loading the dashboard" />;
  if (q.isError || !q.data) return <ErrorState error={q.error} />;
  const d = q.data;
  const stp = d.cycleSeconds.find((c) => c.straightThrough);
  const touched = d.cycleSeconds.find((c) => !c.straightThrough);
  return (
    <>
      <PageTitle title="Dashboard">
        <p className="max-w-lg text-ink-soft text-sm">
          {d.invoices} synthetic invoices. Cycle times are measured on this demo's clock, so they show the shape, not
          real business hours.
        </p>
      </PageTitle>
      <div className="grid gap-8 lg:grid-cols-[1.1fr_1fr]">
        <div className="flex flex-col gap-8">
          <section aria-labelledby="stp" className="rounded-sm border border-rule bg-sheet p-5">
            <h2 id="stp" className="font-bold text-lg">
              Straight-through rate
            </h2>
            <p className="mt-1 text-ink-soft text-sm">
              Invoices posted with no person touching them: matched within tolerance, under the $5,000 limit, nothing
              suspicious in the text.
            </p>
            <div className="mt-4 flex items-end gap-6">
              <span className="num font-extrabold text-[56px] leading-none tracking-tight">{pct(d.stpRate)}</span>
              <span className="pb-1 text-sm">
                {d.straightThrough} of {d.invoices} invoices
                <br />
                <span className="text-ink-soft">
                  {usdCompact(d.postedValue)} posted, {usdCompact(d.openValue)} still open
                </span>
              </span>
            </div>
            <FlowBar d={d} />
          </section>
          <Section title="Invoices received and posted per week" id="daily">
            <Daily d={d} />
          </Section>
        </div>
        <div className="flex flex-col gap-8">
          <Section title="Cycle time, received to posted" id="cycle">
            <dl className="grid grid-cols-2 gap-4">
              <Stat
                label="No one touched it (median)"
                value={stp ? seconds(stp.p50) : "–"}
                sub={stp ? `p90 ${seconds(stp.p90)}, ${stp.count} invoices` : ""}
              />
              <Stat
                label="A person decided something (median)"
                value={touched ? seconds(touched.p50) : "–"}
                sub={touched ? `p90 ${seconds(touched.p90)}, ${touched.count} invoices` : "None posted yet"}
              />
            </dl>
          </Section>
          <Section title="Why invoices stop" id="exceptions">
            <ExceptionBars d={d} />
          </Section>
          <Section title="Exception agent" id="agent">
            <dl className="grid grid-cols-3 gap-4">
              <Stat
                label="Proposals"
                value={String(d.agent.runs)}
                sub={`${d.agent.llm} Claude, ${d.agent.playbook} playbook`}
              />
              <Stat label="Overridden by policy guard" value={String(d.agent.guardOverrides)} />
              <Stat
                label="Accepted as proposed"
                value={d.agent.decisions ? pct(d.agent.acceptedAsProposed / d.agent.decisions, 0) : "–"}
                sub={`of ${d.agent.decisions} decisions`}
              />
            </dl>
          </Section>
          <Section title="Waiting for approval" id="waiting">
            <ul className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
              {Object.entries(d.pendingApprovals).map(([role, n]) => (
                <li key={role}>
                  <span className="num font-bold">{n}</span>{" "}
                  <span className="text-ink-soft">{ROLE_LABEL[role as Role]}</span>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-ink-soft text-xs">
              Background work:{" "}
              {Object.entries(d.jobs)
                .map(([k, v]) => `${v} jobs ${k}`)
                .join(", ")}
              ;{" "}
              {Object.entries(d.outbox)
                .map(([k, v]) => `${v} messages ${k}`)
                .join(", ")}
              . LLM mode: {d.llmMode}.
            </p>
          </Section>
        </div>
      </div>
    </>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div>
      <dt className="text-ink-soft text-xs">{label}</dt>
      <dd className="num font-extrabold text-2xl tracking-tight">{value}</dd>
      {sub ? <dd className="text-ink-soft text-xs">{sub}</dd> : null}
    </div>
  );
}

function FlowBar({ d }: { d: Dashboard }) {
  const total = Object.values(d.byStatus).reduce((s, n) => s + (n ?? 0), 0) || 1;
  return (
    <div className="mt-5">
      <div className="flex h-3 overflow-hidden rounded-sm" role="img" aria-label="Invoices by status">
        {FLOW.map((s) =>
          d.byStatus[s] ? (
            <span key={s} style={{ width: `${((d.byStatus[s] ?? 0) / total) * 100}%`, background: FLOW_COLOR[s] }} />
          ) : null,
        )}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {FLOW.map((s) =>
          d.byStatus[s] ? (
            <li key={s} className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full" style={{ background: FLOW_COLOR[s] }} aria-hidden />
              {STATUS_LABEL[s]} <span className="num font-semibold">{d.byStatus[s]}</span>
            </li>
          ) : null,
        )}
      </ul>
    </div>
  );
}

function ExceptionBars({ d }: { d: Dashboard }) {
  const max = Math.max(1, ...d.exceptions.map((e) => e.count));
  return (
    <ul className="flex flex-col gap-1.5">
      {d.exceptions.map((e) => (
        <li key={e.code} className="grid grid-cols-[160px_1fr_32px] items-center gap-3 text-sm">
          <span>{EXCEPTION_LABEL[e.code] ?? e.code}</span>
          <span className="h-2.5 rounded-sm bg-rule-soft">
            <span className="block h-full rounded-sm bg-hold" style={{ width: `${(e.count / max) * 100}%` }} />
          </span>
          <span className="num text-right font-semibold">{e.count}</span>
        </li>
      ))}
    </ul>
  );
}

function Daily({ d }: { d: Dashboard }) {
  // Weekly buckets keep the bars readable across five months of synthetic receipts.
  const weeks = new Map<string, { received: number; posted: number }>();
  for (const row of d.daily) {
    const dt = new Date(`${row.day}T12:00:00Z`);
    dt.setUTCDate(dt.getUTCDate() - dt.getUTCDay());
    const k = dt.toISOString().slice(0, 10);
    const w = weeks.get(k) ?? { received: 0, posted: 0 };
    w.received += row.received;
    w.posted += row.posted;
    weeks.set(k, w);
  }
  const data = [...weeks.entries()].sort(([a], [b]) => a.localeCompare(b));
  const max = Math.max(1, ...data.map(([, w]) => w.received));
  const W = 640;
  const H = 150;
  const bw = W / Math.max(1, data.length);
  return (
    <figure>
      <svg
        viewBox={`0 0 ${W} ${H + 18}`}
        className="w-full"
        role="img"
        aria-label="Invoices received and posted per week"
      >
        {data.map(([k, w], i) => {
          const rh = (w.received / max) * H;
          const ph = (w.posted / max) * H;
          return (
            <g key={k}>
              <title>{`Week of ${k}: ${w.received} received, ${w.posted} posted`}</title>
              <rect x={i * bw + 1} y={H - rh} width={bw - 2} height={rh} fill="var(--color-rule)" />
              <rect x={i * bw + bw * 0.25} y={H - ph} width={bw * 0.5} height={ph} fill="var(--color-paid)" />
              {i % 4 === 0 ? (
                <text x={i * bw} y={H + 14} fontSize="10" fill="var(--color-ink-soft)">
                  {new Date(`${k}T12:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
      <figcaption className="mt-1 flex gap-4 text-ink-soft text-xs">
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-3 bg-rule" aria-hidden /> Received (by invoice receipt date)
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-3 bg-paid" aria-hidden /> Posted
        </span>
      </figcaption>
    </figure>
  );
}
