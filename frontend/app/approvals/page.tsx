"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Decide } from "@/components/invoice/ActionPanel";
import { ExceptionChips } from "@/components/ui/marks";
import { Empty, ErrorState, Loading, PageTitle } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { APPROVAL_KIND_LABEL, RESOLUTION_LABEL, ROLE_LABEL, usd, when } from "@/lib/format";
import type { QueueItem } from "@/lib/types";

export default function ApprovalsPage() {
  const { ready, username, user } = useAuth();
  const queue = useQuery({
    queryKey: ["approvals", username],
    queryFn: () => api<QueueItem[]>("/api/approvals"),
    enabled: ready,
  });
  if (!ready || queue.isLoading) return <Loading label="Loading your approvals" />;
  if (queue.isError) return <ErrorState error={queue.error} />;
  const items = queue.data ?? [];
  const roles = user?.roles.map((r) => ROLE_LABEL[r]).join(" and ");
  return (
    <>
      <PageTitle title="Approvals">
        <p className="max-w-xl text-ink-soft text-sm">
          Steps waiting for {roles}. You won't see steps for invoices whose exception you resolved or that you already
          approved once: someone else has to.
        </p>
      </PageTitle>
      {items.length === 0 ? (
        <Empty>
          Nothing is waiting for {user?.displayName}. Try Morgan Diaz (AP manager) or Avery Chen (controller), or Rina
          Khan for buyer price confirmations.
        </Empty>
      ) : (
        <ol className="grid gap-3 lg:grid-cols-2">
          {items.map((a) => (
            <li key={a.id} className="rounded-sm border border-rule bg-sheet p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <Link
                  href={`/invoices/${a.invoiceId}`}
                  className="font-bold text-carbon underline-offset-2 hover:underline"
                >
                  {a.vendorName ?? a.invoiceId}
                </Link>
                <span className="num font-bold">{usd(a.total)}</span>
              </div>
              <p className="mt-0.5 text-ink-soft text-sm">
                {APPROVAL_KIND_LABEL[a.kind]} step {a.step}, {a.invoiceId}
                {a.invoiceNumber ? ` (#${a.invoiceNumber})` : ""}. Waiting since {when(a.createdAt)}.
              </p>
              {a.exceptions.length || a.flags.length ? (
                <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                  <ExceptionChips codes={a.exceptions} flags={a.flags} />
                  {a.resolution ? (
                    <span className="text-ink-soft">Resolved: {RESOLUTION_LABEL[a.resolution]}</span>
                  ) : null}
                </div>
              ) : null}
              {a.flags.includes("SUSPICIOUS_INSTRUCTIONS") ? (
                <p className="mt-2 text-stop text-xs">
                  The invoice text tries to instruct an automated system. Read the document before approving.
                </p>
              ) : null}
              <Decide step={a} compact />
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
