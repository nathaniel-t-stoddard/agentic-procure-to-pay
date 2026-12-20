"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { type ReactNode, useMemo, useState } from "react";
import { EntryForm } from "@/components/invoice/EntryForm";
import { ErrorState } from "@/components/ui/States";
import { api, newIdempotencyKey } from "@/lib/api";
import { hasRole, useAuth } from "@/lib/auth";
import { APPROVAL_KIND_LABEL, day, RESOLUTION_LABEL, ROLE_LABEL, usd, when } from "@/lib/format";
import type { Approval, CodingLine, InvoiceDetail, Policy } from "@/lib/types";

function Panel({
  title,
  children,
  tone = "carbon",
}: {
  title: string;
  children: ReactNode;
  tone?: "carbon" | "hold" | "paid" | "stop";
}) {
  const border = { carbon: "border-carbon", hold: "border-hold", paid: "border-paid", stop: "border-stop" }[tone];
  return (
    <section aria-labelledby="action-title" className={clsx("rounded-sm border-t-4 bg-sheet p-4 shadow-sm", border)}>
      <h2 id="action-title" className="mb-3 font-bold text-lg">
        {title}
      </h2>
      {children}
    </section>
  );
}

export function useRefreshInvoice() {
  const qc = useQueryClient();
  return () => {
    for (const key of ["invoice", "board", "approvals", "dashboard", "audit"])
      void qc.invalidateQueries({ queryKey: [key] });
  };
}

export function ActionPanel({ invoice }: { invoice: InvoiceDetail }) {
  const { user } = useAuth();
  const clerk = hasRole(user, "ap_clerk", "ap_manager");
  switch (invoice.status) {
    case "exception":
      return (
        <Panel title="Decide the exception" tone="hold">
          {clerk ? (
            <ResolveForm invoice={invoice} />
          ) : (
            <p className="text-sm">
              An AP specialist or manager decides exceptions. Switch persona to act on this one.
            </p>
          )}
        </Panel>
      );
    case "needs_entry":
      return (
        <Panel title="Key in this invoice" tone="hold">
          {clerk ? (
            <EntryForm invoice={invoice} />
          ) : (
            <p className="text-sm">
              The document has no text layer and no recorded vision read. An AP specialist keys it in.
            </p>
          )}
        </Panel>
      );
    case "pending_approval":
    case "on_hold":
    case "approved":
    case "posting":
      return (
        <Panel title={invoice.status === "on_hold" ? "On hold" : "Approval chain"}>
          {invoice.holdReason ? <p className="mb-3 text-sm">{invoice.holdReason}.</p> : null}
          <ApprovalChain invoice={invoice} />
          {invoice.status === "on_hold" && invoice.resolution === "hold_for_receipt" ? (
            <ReceiveShipment invoice={invoice} />
          ) : null}
        </Panel>
      );
    case "posted":
      return (
        <Panel title="Posted to the ERP" tone="paid">
          <p className="text-sm">
            ERP document <strong>{invoice.erpDocument}</strong>, posted {when(invoice.postedAt)}. Payment is scheduled
            for the due date{invoice.dueDate ? `, ${day(invoice.dueDate)}` : ""}.{" "}
            {invoice.straightThrough
              ? "It matched within tolerance and under the straight-through limit, so no one had to touch it."
              : "It was posted after the approvals below."}
          </p>
          {invoice.approvals.length ? <ApprovalChain invoice={invoice} /> : null}
        </Panel>
      );
    case "rejected":
    case "failed":
      return (
        <Panel title={invoice.status === "rejected" ? "Rejected" : "Failed"} tone="stop">
          <p className="text-sm">
            {invoice.resolution ? RESOLUTION_LABEL[invoice.resolution] : "Refused"}. Nothing was posted or paid.
          </p>
        </Panel>
      );
    default:
      return (
        <Panel title="Processing">
          <p className="text-sm text-ink-soft">Reading and matching the document. This page updates on its own.</p>
        </Panel>
      );
  }
}

function ResolveForm({ invoice }: { invoice: InvoiceDetail }) {
  const refresh = useRefreshInvoice();
  const proposal = invoice.agentRuns[0]?.proposal ?? null;
  const allowed = invoice.allowedResolutions;
  const suggested = allowed.find((a) => a.value === proposal?.resolution)?.value ?? allowed[0]?.value ?? "";
  const [resolution, setResolution] = useState(suggested);
  const [comment, setComment] = useState("");
  const draft = proposal?.drafts[0] ?? null;
  const [sendEmail, setSendEmail] = useState(Boolean(draft));
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [body, setBody] = useState(draft?.body ?? "");
  const [coding, setCoding] = useState<CodingLine[]>(proposal?.coding ?? []);
  const [key] = useState(newIdempotencyKey);
  const needsCoding = resolution === "route_for_coding_approval";

  const submit = useMutation({
    mutationFn: () =>
      api(`/api/invoices/${invoice.id}/resolve`, {
        body: {
          resolution,
          comment: comment || null,
          email: draft && sendEmail ? { to: draft.to, subject, body } : null,
          coding: needsCoding ? coding : null,
        },
        idempotencyKey: `${key}:${resolution}`,
      }),
    onSuccess: refresh,
  });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit.mutate();
      }}
      className="flex flex-col gap-4"
    >
      <fieldset>
        <legend className="mb-1.5 text-ink-soft text-sm">
          Only the options policy allows for {invoice.exceptions.length === 1 ? "this exception" : "these exceptions"}{" "}
          are offered.
        </legend>
        <div className="flex flex-col gap-1">
          {allowed.map((opt) => (
            <label
              key={opt.value}
              className={clsx(
                "flex cursor-pointer gap-3 rounded-sm border px-3 py-2",
                resolution === opt.value ? "border-carbon bg-carbon-wash/60" : "border-rule hover:border-ink-soft",
              )}
            >
              <input
                type="radio"
                name="resolution"
                value={opt.value}
                checked={resolution === opt.value}
                onChange={() => setResolution(opt.value)}
                className="mt-1 accent-carbon"
              />
              <span>
                <span className="font-semibold text-sm">
                  {RESOLUTION_LABEL[opt.value] ?? opt.value}
                  {opt.value === proposal?.resolution ? (
                    <span className="ml-2 font-normal text-carbon text-xs">the agent's suggestion</span>
                  ) : null}
                </span>
                <span className="block text-ink-soft text-xs">{opt.help}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      {needsCoding ? (
        <CodingEditor lines={coding} onChange={setCoding} total={invoice.extraction?.invoice?.subtotal} />
      ) : null}

      {draft ? (
        <fieldset className="rounded-sm border border-rule p-3">
          <legend className="px-1 font-semibold text-sm">Email drafted by the agent</legend>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={sendEmail}
              onChange={(e) => setSendEmail(e.target.checked)}
              className="accent-carbon"
            />
            Send it with this decision
          </label>
          {sendEmail ? (
            <div className="mt-2 flex flex-col gap-2 text-sm">
              <p>
                <span className="text-ink-soft">To </span>
                <strong>{draft.to}</strong>
                <span className="text-ink-soft text-xs">
                  {" "}
                  (
                  {draft.recipient === "vendor_contact_on_file"
                    ? "contact from the vendor master, not the invoice"
                    : draft.recipient}
                  )
                </span>
              </p>
              <input
                aria-label="Subject"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                className="rounded-sm border border-rule px-2 py-1"
              />
              <textarea
                aria-label="Email body"
                value={body}
                onChange={(e) => setBody(e.target.value)}
                rows={6}
                className="rounded-sm border border-rule px-2 py-1.5"
              />
            </div>
          ) : null}
        </fieldset>
      ) : null}

      <label className="flex flex-col gap-1 text-sm">
        <span className="text-ink-soft">Note for the audit log (optional)</span>
        <input
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          className="rounded-sm border border-rule px-2 py-1.5"
        />
      </label>
      {submit.isError ? <ErrorState error={submit.error} /> : null}
      <div>
        <button
          type="submit"
          disabled={!resolution || submit.isPending}
          className="rounded-sm bg-ink px-4 py-2 font-semibold text-white hover:bg-carbon disabled:opacity-60"
        >
          {submit.isPending ? "Recording" : `${RESOLUTION_LABEL[resolution] ?? "Decide"}`}
        </button>
      </div>
    </form>
  );
}

function CodingEditor({
  lines,
  onChange,
  total,
}: {
  lines: CodingLine[];
  onChange: (l: CodingLine[]) => void;
  total?: string;
}) {
  const policy = useQuery({ queryKey: ["policy"], queryFn: () => api<Policy>("/api/policy"), staleTime: 600_000 });
  const sum = useMemo(() => lines.reduce((s, l) => s + Number(l.amount || 0), 0), [lines]);
  const balanced = total ? Math.abs(sum - Number(total)) < 0.005 : true;
  const set = (i: number, patch: Partial<CodingLine>) =>
    onChange(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  return (
    <fieldset className="rounded-sm border border-rule p-3">
      <legend className="px-1 font-semibold text-sm">GL coding (the invoice has no PO)</legend>
      <div className="flex flex-col gap-2">
        {lines.map((l, i) => (
          <div key={i} className="grid grid-cols-[1fr_1fr_110px] gap-2 text-sm">
            <select
              aria-label="GL account"
              value={l.gl_account}
              onChange={(e) => set(i, { gl_account: e.target.value })}
              className="rounded-sm border border-rule px-1.5 py-1"
            >
              {Object.entries(policy.data?.chartOfAccounts ?? { [l.gl_account]: l.gl_account }).map(([k, v]) => (
                <option key={k} value={k}>
                  {k} {v}
                </option>
              ))}
            </select>
            <select
              aria-label="Cost center"
              value={l.cost_center}
              onChange={(e) => set(i, { cost_center: e.target.value })}
              className="rounded-sm border border-rule px-1.5 py-1"
            >
              {Object.entries(policy.data?.costCenters ?? { [l.cost_center]: l.cost_center }).map(([k, v]) => (
                <option key={k} value={k}>
                  {k} {v}
                </option>
              ))}
            </select>
            <input
              aria-label="Amount"
              inputMode="decimal"
              value={l.amount}
              onChange={(e) => set(i, { amount: e.target.value })}
              className="num rounded-sm border border-rule px-2 py-1 text-right"
            />
          </div>
        ))}
      </div>
      <p className={clsx("mt-2 text-xs", balanced ? "text-ink-soft" : "font-semibold text-stop")}>
        Coded {usd(sum)} of {usd(total)} before tax and shipping
        {balanced ? "" : ". The lines must add up to the subtotal."}
      </p>
    </fieldset>
  );
}

function stepLabel(a: Approval): string {
  return `${APPROVAL_KIND_LABEL[a.kind]}: ${ROLE_LABEL[a.requiredRole]}`;
}

function ApprovalChain({ invoice }: { invoice: InvoiceDetail }) {
  const { user } = useAuth();
  const steps = [...invoice.approvals].sort((a, b) => a.id - b.id);
  const next = steps.find((s) => s.status === "pending");
  if (!steps.length) return <p className="text-ink-soft text-sm">No approval steps.</p>;
  return (
    <ol className="flex flex-col gap-2">
      {steps.map((s) => (
        <li key={s.id} className="rounded-sm border border-rule p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-semibold text-sm">{stepLabel(s)}</span>
            <span
              className={clsx(
                "text-xs",
                s.status === "approved" ? "text-paid" : s.status === "rejected" ? "text-stop" : "text-ink-soft",
              )}
            >
              {s.status === "pending"
                ? s.id === next?.id
                  ? "Waiting"
                  : "Queued"
                : `${s.status === "approved" ? "Approved" : s.status === "rejected" ? "Rejected" : "Cancelled"} by ${s.decidedBy} ${when(s.decidedAt)}`}
            </span>
          </div>
          {s.comment ? <p className="mt-1 text-ink-soft text-xs">“{s.comment}”</p> : null}
          {s.id === next?.id && user?.roles.includes(s.requiredRole) ? <Decide step={s} /> : null}
          {s.id === next?.id && user && !user.roles.includes(s.requiredRole) ? (
            <p className="mt-1 text-ink-soft text-xs">
              This step needs the {ROLE_LABEL[s.requiredRole]} role. Switch persona to decide it.
            </p>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

export function Decide({ step, compact }: { step: Approval; compact?: boolean }) {
  const refresh = useRefreshInvoice();
  const [comment, setComment] = useState("");
  const [verification, setVerification] = useState("");
  const [key] = useState(newIdempotencyKey);
  const bank = step.kind === "bank_change";
  const decide = useMutation({
    mutationFn: (decision: "approve" | "reject") =>
      api(`/api/approvals/${step.id}`, {
        body: { decision, comment: comment || null, verification: bank ? verification : null },
        idempotencyKey: `${key}:${decision}`,
      }),
    onSuccess: refresh,
  });
  return (
    <div className={clsx("flex flex-col gap-2", compact ? "mt-2" : "mt-3")}>
      {bank ? (
        <label className="flex flex-col gap-1 text-sm">
          <span>
            How did you verify the new bank details?{" "}
            <span className="text-ink-soft text-xs">
              Call the contact on file at the number in the vendor master, never one from the invoice.
            </span>
          </span>
          <textarea
            value={verification}
            onChange={(e) => setVerification(e.target.value)}
            rows={2}
            className="rounded-sm border border-rule px-2 py-1.5"
          />
        </label>
      ) : null}
      <input
        aria-label="Comment"
        placeholder="Comment (optional)"
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        className="rounded-sm border border-rule px-2 py-1.5 text-sm"
      />
      {decide.isError ? <ErrorState error={decide.error} /> : null}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => decide.mutate("approve")}
          disabled={decide.isPending}
          className="rounded-sm bg-paid px-3 py-1.5 font-semibold text-sm text-white hover:brightness-110 disabled:opacity-60"
        >
          Approve
        </button>
        <button
          type="button"
          onClick={() => decide.mutate("reject")}
          disabled={decide.isPending}
          className="rounded-sm border border-stop px-3 py-1.5 font-semibold text-sm text-stop hover:bg-stop-wash disabled:opacity-60"
        >
          Reject
        </button>
      </div>
    </div>
  );
}

function ReceiveShipment({ invoice }: { invoice: InvoiceDetail }) {
  const { user } = useAuth();
  const refresh = useRefreshInvoice();
  const receive = useMutation({
    mutationFn: () => api(`/api/invoices/${invoice.id}/receive-shipment`, { method: "POST" }),
    onSuccess: refresh,
  });
  if (!hasRole(user, "buyer", "ap_clerk", "ap_manager")) return null;
  return (
    <div className="mt-3 rounded-sm border border-rule border-dashed p-3 text-sm">
      <p>
        The rest of the order is on an advance ship notice. When the dock receives it, record the receipt and the
        invoice is matched again.
      </p>
      {receive.isError ? <ErrorState error={receive.error} /> : null}
      <button
        type="button"
        onClick={() => receive.mutate()}
        disabled={receive.isPending || receive.isSuccess}
        className="mt-2 rounded-sm bg-ink px-3 py-1.5 font-semibold text-white hover:bg-carbon disabled:opacity-60"
      >
        {receive.isSuccess ? "Receipt recorded" : "Record the receipt"}
      </button>
    </div>
  );
}
