"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { ErrorState, Loading, PageTitle } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { humanize, when } from "@/lib/format";
import type { AuditEvent, AuditVerify } from "@/lib/types";

const PEOPLE_ONLY = "people";

export default function AuditPage() {
  const { ready, username } = useAuth();
  const [filter, setFilter] = useState("");
  const log = useQuery({
    queryKey: ["audit", username],
    queryFn: () => api<AuditEvent[]>("/api/audit?limit=1000"),
    enabled: ready,
  });
  const verify = useMutation({ mutationFn: () => api<AuditVerify>("/api/audit/verify") });
  const rows = (log.data ?? []).filter((e) => {
    if (filter === PEOPLE_ONLY) return !e.actor.includes(":");
    if (filter === "agent") return e.actor.startsWith("agent:") || e.actor.startsWith("mcp:");
    if (filter === "erp") return e.actor === "system:poster" || e.actor === "system:erp";
    return true;
  });
  return (
    <>
      <PageTitle title="Audit log">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-2">
            <span className="text-ink-soft">Show</span>
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              className="rounded-sm border border-rule bg-sheet px-2 py-1"
            >
              <option value="">Everything</option>
              <option value={PEOPLE_ONLY}>People's decisions only</option>
              <option value="erp">ERP postings and bank changes</option>
              <option value="agent">Agent and MCP proposals</option>
            </select>
          </label>
          <button
            type="button"
            onClick={() => verify.mutate()}
            disabled={verify.isPending}
            className="rounded-sm bg-ink px-3 py-1.5 font-semibold text-white hover:bg-carbon disabled:opacity-60"
          >
            {verify.isPending ? "Checking" : "Verify the hash chain"}
          </button>
        </div>
      </PageTitle>
      {verify.data ? (
        <p
          role="status"
          className={`mb-4 rounded-sm border-l-4 px-3 py-2 text-sm ${verify.data.intact ? "border-paid bg-paid-wash" : "border-stop bg-stop-wash"}`}
        >
          {verify.data.intact
            ? `All ${verify.data.rows.toLocaleString()} entries recomputed; every hash links to the one before it.`
            : `${verify.data.broken} entries don't match, starting at entry ${verify.data.firstBreak}.`}{" "}
          The application's database role can only insert and read this table, and a trigger refuses updates and deletes
          for everyone.
        </p>
      ) : null}
      {verify.isError ? <ErrorState error={verify.error} /> : null}
      {!ready || log.isLoading ? (
        <Loading label="Loading the audit log" />
      ) : log.isError ? (
        <ErrorState error={log.error} />
      ) : (
        <div className="overflow-x-auto rounded-sm border border-rule bg-sheet">
          <table className="w-full min-w-[900px] text-sm">
            <caption className="sr-only">Audit events, newest first</caption>
            <thead>
              <tr className="border-ink border-b text-left text-ink-soft text-xs">
                <th className="px-3 py-2 font-semibold">#</th>
                <th className="px-3 py-2 font-semibold">When</th>
                <th className="px-3 py-2 font-semibold">Who</th>
                <th className="px-3 py-2 font-semibold">What</th>
                <th className="px-3 py-2 font-semibold">Invoice</th>
                <th className="px-3 py-2 font-semibold">Details</th>
                <th className="px-3 py-2 font-semibold">Hash</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} className="border-rule-soft border-b align-top">
                  <td className="num px-3 py-1.5 text-ink-soft">{e.id}</td>
                  <td className="num whitespace-nowrap px-3 py-1.5 text-ink-soft">{when(e.at)}</td>
                  <td
                    className={`whitespace-nowrap px-3 py-1.5 ${e.actor.includes(":") ? "text-ink-soft" : "font-semibold"}`}
                  >
                    {e.actor}
                  </td>
                  <td className="whitespace-nowrap px-3 py-1.5">{humanize(e.action)}</td>
                  <td className="whitespace-nowrap px-3 py-1.5">
                    {e.invoiceId ? (
                      <Link
                        href={`/invoices/${e.invoiceId}`}
                        className="text-carbon underline-offset-2 hover:underline"
                      >
                        {e.invoiceId}
                      </Link>
                    ) : null}
                  </td>
                  <td
                    className="max-w-[420px] truncate px-3 py-1.5 text-ink-soft text-xs"
                    title={JSON.stringify(e.details)}
                  >
                    {JSON.stringify(e.details)}
                  </td>
                  <td className="px-3 py-1.5 font-mono text-[11px] text-ink-soft">{e.hash?.slice(0, 10)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
