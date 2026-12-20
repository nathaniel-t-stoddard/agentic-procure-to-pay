"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { Chip, ExceptionChips } from "@/components/ui/marks";
import { ErrorState, Loading, PageTitle } from "@/components/ui/States";
import { api } from "@/lib/api";
import { hasRole, useAuth } from "@/lib/auth";
import { COLUMN_LABEL, day, RESOLUTION_LABEL, ROLE_LABEL, usd, usdCompact } from "@/lib/format";
import type { Board, InvoiceSummary } from "@/lib/types";

const COLUMN_HINT: Record<string, string> = {
  inbox: "Being read and matched",
  needs_entry: "Scans the system couldn't read: key them in",
  exception: "The agent has a suggestion; a person decides",
  pending_approval: "Matched or resolved; waiting on the approval chain",
  on_hold: "Waiting on a vendor, a buyer or a receipt",
  approved: "Being posted to the ERP",
  posted: "In the ERP and scheduled for payment",
  rejected: "Duplicates and invoices refused",
};

function matches(inv: InvoiceSummary, q: string): boolean {
  if (!q) return true;
  const hay = [inv.id, inv.vendorName, inv.invoiceNumber, inv.poNumber, inv.erpDocument, ...inv.exceptions]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return hay.includes(q.toLowerCase());
}

export default function InvoicesPage() {
  const { ready, username, user } = useAuth();
  const [q, setQ] = useState("");
  const board = useQuery({
    queryKey: ["board", username],
    queryFn: () => api<Board>("/api/invoices"),
    enabled: ready,
    refetchInterval: 5_000,
  });
  const grouped = useMemo(() => {
    const out = new Map<string, InvoiceSummary[]>();
    for (const col of board.data?.columns ?? []) {
      out.set(
        col.key,
        (board.data?.items ?? []).filter((i) => col.statuses.includes(i.status) && matches(i, q)),
      );
    }
    return out;
  }, [board.data, q]);

  if (!ready || board.isLoading) return <Loading label="Loading invoices" />;
  if (board.isError) return <ErrorState error={board.error} />;
  const columns = board.data?.columns ?? [];
  return (
    <>
      <PageTitle title="Invoices">
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-sm">
            <span className="sr-only">Filter invoices</span>
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Vendor, invoice, PO or exception"
              className="w-72 rounded-sm border border-rule bg-sheet px-2.5 py-1.5"
            />
          </label>
          {hasRole(user, "ap_clerk", "ap_manager") ? <UploadButton /> : null}
        </div>
      </PageTitle>
      <div className="-mx-5 overflow-x-auto px-5 pb-4">
        <div className="grid auto-cols-[minmax(250px,1fr)] grid-flow-col gap-3">
          {columns.map((col) => {
            const items = grouped.get(col.key) ?? [];
            const value = items.reduce((s, i) => s + Number(i.total ?? 0), 0);
            return (
              <section key={col.key} aria-labelledby={`col-${col.key}`} className="flex min-w-0 flex-col">
                <header className="border-ink border-b-2 pb-1.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <h2 id={`col-${col.key}`} className="font-bold">
                      {COLUMN_LABEL[col.key] ?? col.key}
                    </h2>
                    <span className="num font-semibold text-sm">{items.length}</span>
                  </div>
                  <div className="flex items-baseline justify-between gap-2 text-ink-soft text-xs">
                    <p>{COLUMN_HINT[col.key]}</p>
                    {value > 0 ? <span className="num shrink-0">{usdCompact(value)}</span> : null}
                  </div>
                </header>
                <ol className="mt-2 flex max-h-[calc(100vh-15rem)] flex-col gap-1.5 overflow-y-auto pr-1">
                  {items.map((inv) => (
                    <li key={inv.id}>
                      <InvoiceCard inv={inv} />
                    </li>
                  ))}
                  {items.length === 0 ? <li className="py-3 text-ink-soft text-xs">Nothing here.</li> : null}
                </ol>
              </section>
            );
          })}
        </div>
      </div>
    </>
  );
}

function InvoiceCard({ inv }: { inv: InvoiceSummary }) {
  return (
    <Link
      href={`/invoices/${inv.id}`}
      className={clsx(
        "block rounded-sm border bg-sheet px-2.5 py-2 hover:border-carbon",
        inv.flags.includes("SUSPICIOUS_INSTRUCTIONS") ? "border-stop/50" : "border-rule",
      )}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate font-semibold text-sm">{inv.vendorName ?? "Scanned document"}</span>
        <span className="num shrink-0 font-semibold text-sm">{usd(inv.total)}</span>
      </div>
      <div className="mt-0.5 flex items-baseline justify-between gap-2 text-ink-soft text-xs">
        <span className="truncate">
          {inv.invoiceNumber ? `#${inv.invoiceNumber}` : `Received ${day(inv.receivedOn)}`}
          {inv.poNumber ? `, ${inv.poNumber}` : ""}
        </span>
        <span className="shrink-0">{inv.id}</span>
      </div>
      {inv.exceptions.length || inv.flags.length ? (
        <div className="mt-1.5">
          <ExceptionChips codes={inv.exceptions} flags={inv.flags} />
        </div>
      ) : null}
      <CardFooter inv={inv} />
    </Link>
  );
}

function CardFooter({ inv }: { inv: InvoiceSummary }) {
  if (inv.status === "exception" && inv.agentResolution)
    return (
      <p className="mt-1.5 text-xs">
        <span className="text-ink-soft">Agent suggests: </span>
        {RESOLUTION_LABEL[inv.agentResolution] ?? inv.agentResolution}
      </p>
    );
  if (inv.status === "pending_approval" && inv.pendingRole)
    return <p className="mt-1.5 text-ink-soft text-xs">Next: {ROLE_LABEL[inv.pendingRole]}</p>;
  if (inv.status === "on_hold" && inv.holdReason)
    return <p className="mt-1.5 text-ink-soft text-xs">{inv.holdReason}</p>;
  if (inv.status === "posted")
    return (
      <p className="mt-1.5 flex items-center gap-1.5 text-xs">
        <Chip ink="paid">{inv.erpDocument}</Chip>
        {inv.straightThrough ? <span className="text-ink-soft">No one touched it</span> : null}
      </p>
    );
  return null;
}

function UploadButton() {
  const input = useRef<HTMLInputElement>(null);
  const qc = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api<{ id: string }>("/api/invoices", { form });
    },
    onSuccess: (r) => {
      setMessage(`Received as ${r.id}`);
      void qc.invalidateQueries({ queryKey: ["board"] });
    },
    onError: (e) => setMessage(e instanceof Error ? e.message : "Upload failed"),
  });
  return (
    <div className="flex items-center gap-2">
      <input
        ref={input}
        type="file"
        accept="application/pdf"
        className="sr-only"
        aria-label="Upload an invoice PDF"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) upload.mutate(f);
          e.target.value = "";
        }}
      />
      <button
        type="button"
        onClick={() => input.current?.click()}
        disabled={upload.isPending}
        className="rounded-sm bg-ink px-3 py-1.5 font-semibold text-sm text-white hover:bg-carbon disabled:opacity-60"
      >
        {upload.isPending ? "Uploading" : "Upload invoice"}
      </button>
      {message ? (
        <span className="text-ink-soft text-xs" role="status">
          {message}
        </span>
      ) : null}
    </div>
  );
}
