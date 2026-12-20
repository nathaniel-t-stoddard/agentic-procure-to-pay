import { Section } from "@/components/ui/States";
import { humanize, when } from "@/lib/format";
import type { AuditEvent, InvoiceDetail } from "@/lib/types";

function describe(e: AuditEvent): string {
  const d = e.details as Record<string, unknown>;
  if (e.action === "invoice.transition" || (d.from && d.to))
    return `${humanize(String(d.from ?? ""))} to ${humanize(String(d.to ?? ""))}`;
  if (typeof d.to === "string") return `To ${humanize(d.to)}${d.erpDocument ? `, ${d.erpDocument}` : ""}`;
  if (typeof d.resolution === "string") return humanize(d.resolution);
  if (typeof d.reason === "string") return d.reason;
  return "";
}

export function History({ invoice }: { invoice: InvoiceDetail }) {
  const retries = invoice.jobs.filter((j) => j.attempts > 1);
  return (
    <Section
      title="History"
      id="history"
      aside={<span className="text-ink-soft text-xs">From the hash-chained audit log</span>}
    >
      <ol className="flex flex-col">
        {invoice.events.map((e) => (
          <li key={e.id} className="grid grid-cols-[130px_150px_1fr] gap-3 border-rule-soft border-b py-1.5 text-sm">
            <span className="num text-ink-soft text-xs">{when(e.at)}</span>
            <span className={e.actor.startsWith("system:") ? "text-ink-soft" : "font-semibold"}>
              {e.actor.replace("system:", "")}
            </span>
            <span>
              {humanize(e.action)}
              <span className="text-ink-soft">{describe(e) ? `: ${describe(e)}` : ""}</span>
            </span>
          </li>
        ))}
      </ol>
      {retries.length ? (
        <p className="mt-2 text-ink-soft text-xs">
          {retries.map((j) => `${humanize(j.kind)} took ${j.attempts} attempts`).join("; ")}. The ERP was set to fail
          some requests on purpose; idempotency keys kept every retry from posting twice.
        </p>
      ) : null}
      {invoice.outbox.length ? (
        <details className="mt-3">
          <summary className="cursor-pointer font-semibold text-sm">Messages sent ({invoice.outbox.length})</summary>
          <ul className="mt-2 flex flex-col gap-2">
            {invoice.outbox.map((m) => (
              <li key={m.id} className="rounded-sm border border-rule p-2.5 text-sm">
                <p className="text-ink-soft text-xs">
                  {m.topic === "email"
                    ? `Email to ${String(m.payload.to)}`
                    : `Slack ${String(m.payload.channel ?? "")}`}
                  , {m.status} {when(m.sent_at ?? m.created_at)}
                </p>
                <p className="mt-0.5 whitespace-pre-wrap">{String(m.payload.subject ?? m.payload.text ?? "")}</p>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </Section>
  );
}
