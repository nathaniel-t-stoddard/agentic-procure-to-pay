"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ActionPanel } from "@/components/invoice/ActionPanel";
import { AgentPanel } from "@/components/invoice/AgentPanel";
import { DocumentPane } from "@/components/invoice/DocumentPane";
import { ExtractedFields } from "@/components/invoice/ExtractedFields";
import { History } from "@/components/invoice/History";
import { MatchTable } from "@/components/invoice/MatchTable";
import { ExceptionChips, Stamp } from "@/components/ui/marks";
import { ErrorState, Loading } from "@/components/ui/States";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { day, ROLE_LABEL, usd } from "@/lib/format";
import type { InvoiceDetail } from "@/lib/types";

function stampDetail(inv: InvoiceDetail): string | null {
  if (inv.status === "posted") return inv.erpDocument;
  if (inv.status === "pending_approval" && inv.pendingRole) return ROLE_LABEL[inv.pendingRole];
  return null;
}

export default function InvoicePage() {
  const { id } = useParams<{ id: string }>();
  const { ready, username } = useAuth();
  const inv = useQuery({
    queryKey: ["invoice", username, id],
    queryFn: () => api<InvoiceDetail>(`/api/invoices/${id}`),
    enabled: ready,
    retry: false,
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d) return false;
      const busy =
        ["received", "extracting", "matching", "approved", "posting"].includes(d.status) ||
        d.jobs.some((j) => j.status === "queued" || j.status === "running");
      return busy ? 1_000 : false;
    },
  });
  if (!ready || inv.isLoading) return <Loading label="Loading invoice" />;
  if (inv.error instanceof ApiError && inv.error.status === 404)
    return (
      <div className="max-w-xl rounded-sm border border-rule bg-sheet p-6">
        <h1 className="font-bold text-xl">No invoice {id}</h1>
        <Link href="/" className="mt-3 inline-block text-carbon underline underline-offset-2">
          Back to invoices
        </Link>
      </div>
    );
  if (inv.isError || !inv.data) return <ErrorState error={inv.error} />;
  const d = inv.data;
  const x = d.extraction?.invoice;
  return (
    <article>
      <nav aria-label="Breadcrumb" className="mb-3 text-sm">
        <Link href="/" className="text-carbon underline-offset-2 hover:underline">
          Invoices
        </Link>
        <span className="text-ink-soft"> / {d.id}</span>
      </nav>
      <header className="mb-6 flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0">
          <h1 className="font-extrabold text-2xl tracking-tight">{d.vendorName ?? "Scanned document"}</h1>
          <p className="mt-1 text-ink-soft">
            {d.invoiceNumber ? `Invoice ${d.invoiceNumber}` : d.id}
            {d.invoiceDate ? `, dated ${day(d.invoiceDate)}` : ""}
            {d.poNumber ? `, against ${d.poNumber}` : x?.po_reference ? `, PO printed as "${x.po_reference}"` : ""}
            {d.dueDate ? `. Due ${day(d.dueDate)}.` : ""}
          </p>
          <div className="mt-2">
            <ExceptionChips codes={d.exceptions} flags={d.flags} />
          </div>
        </div>
        <div className="flex items-center gap-6">
          <div className="text-right">
            {d.total ? <div className="num font-extrabold text-3xl tracking-tight">{usd(d.total)}</div> : null}
            <div className="text-ink-soft text-xs">Received {day(d.receivedOn)}</div>
          </div>
          <Stamp key={d.status} status={d.status} detail={stampDetail(d)} animate />
        </div>
      </header>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,46fr)_minmax(0,54fr)]">
        <DocumentPane invoiceId={d.id} filename={d.document?.filename} />
        <div className="flex min-w-0 flex-col gap-6">
          <ActionPanel invoice={d} />
          {d.agentRuns.length ? <AgentPanel runs={d.agentRuns} /> : null}
          <ExtractedFields extraction={d.extraction} />
          {d.match ? <MatchTable match={d.match} /> : null}
          <History invoice={d} />
        </div>
      </div>
    </article>
  );
}
