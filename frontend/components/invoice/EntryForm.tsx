"use client";

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorState } from "@/components/ui/States";
import { api } from "@/lib/api";
import type { ExtractedLine, InvoiceDetail } from "@/lib/types";
import { useRefreshInvoice } from "./ActionPanel";

const HEAD: { key: string; label: string; type?: string; wide?: boolean }[] = [
  { key: "vendor_name", label: "Vendor name", wide: true },
  { key: "vendor_tax_id", label: "Vendor tax ID" },
  { key: "invoice_number", label: "Invoice number" },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "due_date", label: "Due date", type: "date" },
  { key: "po_reference", label: "PO reference" },
  { key: "remit_bank_name", label: "Remit-to bank" },
  { key: "remit_account", label: "Remit-to account" },
];
const TOTALS = ["subtotal", "tax", "shipping", "total"] as const;
const EMPTY_LINE: ExtractedLine = { description: "", sku: "", quantity: "", unit_price: "", amount: "" };

export function EntryForm({ invoice }: { invoice: InvoiceDetail }) {
  const refresh = useRefreshInvoice();
  const seed = invoice.extraction?.invoice;
  const [head, setHead] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      [...HEAD.map((h) => h.key), ...TOTALS, "notes"].map((k) => [
        k,
        String((seed as Record<string, unknown> | undefined)?.[k] ?? ""),
      ]),
    ),
  );
  const [lines, setLines] = useState<ExtractedLine[]>(seed?.lines.length ? seed.lines : [{ ...EMPTY_LINE }]);
  const submit = useMutation({
    mutationFn: () =>
      api(`/api/invoices/${invoice.id}/entry`, {
        body: {
          invoice: {
            ...Object.fromEntries(Object.entries(head).map(([k, v]) => [k, v === "" ? null : v])),
            notes: head.notes ?? "",
            shipping: head.shipping || "0.00",
            lines: lines.map((l) => ({ ...l, sku: l.sku || null })),
          },
        },
      }),
    onSuccess: refresh,
  });
  const setLine = (i: number, patch: Partial<ExtractedLine>) =>
    setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit.mutate();
      }}
      className="flex flex-col gap-4 text-sm"
    >
      <p className="text-ink-soft">
        This is a scan with no text layer. Copy the fields from the document on the left; the invoice then goes through
        the same matching and controls as one read automatically.
      </p>
      <div className="grid grid-cols-2 gap-3">
        {HEAD.map((h) => (
          <label key={h.key} className={h.wide ? "col-span-2 flex flex-col gap-1" : "flex flex-col gap-1"}>
            <span className="text-ink-soft text-xs">{h.label}</span>
            <input
              type={h.type ?? "text"}
              value={head[h.key] ?? ""}
              onChange={(e) => setHead({ ...head, [h.key]: e.target.value })}
              className="rounded-sm border border-rule px-2 py-1"
            />
          </label>
        ))}
      </div>
      <fieldset>
        <legend className="mb-1 text-ink-soft text-xs">Line items</legend>
        <div className="flex flex-col gap-1.5">
          {lines.map((l, i) => (
            <div key={i} className="grid grid-cols-[1fr_90px_60px_80px_90px_auto] gap-1.5">
              <input
                aria-label={`Line ${i + 1} description`}
                value={l.description}
                onChange={(e) => setLine(i, { description: e.target.value })}
                className="rounded-sm border border-rule px-1.5 py-1"
              />
              <input
                aria-label={`Line ${i + 1} SKU`}
                placeholder="SKU"
                value={l.sku ?? ""}
                onChange={(e) => setLine(i, { sku: e.target.value })}
                className="rounded-sm border border-rule px-1.5 py-1"
              />
              <input
                aria-label={`Line ${i + 1} quantity`}
                placeholder="Qty"
                inputMode="decimal"
                value={l.quantity}
                onChange={(e) => setLine(i, { quantity: e.target.value })}
                className="num rounded-sm border border-rule px-1.5 py-1 text-right"
              />
              <input
                aria-label={`Line ${i + 1} unit price`}
                placeholder="Price"
                inputMode="decimal"
                value={l.unit_price}
                onChange={(e) => setLine(i, { unit_price: e.target.value })}
                className="num rounded-sm border border-rule px-1.5 py-1 text-right"
              />
              <input
                aria-label={`Line ${i + 1} amount`}
                placeholder="Amount"
                inputMode="decimal"
                value={l.amount}
                onChange={(e) => setLine(i, { amount: e.target.value })}
                className="num rounded-sm border border-rule px-1.5 py-1 text-right"
              />
              <button
                type="button"
                onClick={() => setLines(lines.filter((_, j) => j !== i))}
                disabled={lines.length === 1}
                className="px-1.5 text-ink-soft hover:text-stop disabled:opacity-30"
                aria-label={`Remove line ${i + 1}`}
              >
                ✕
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          onClick={() => setLines([...lines, { ...EMPTY_LINE }])}
          className="mt-1.5 text-carbon text-xs underline underline-offset-2"
        >
          Add a line
        </button>
      </fieldset>
      <div className="grid grid-cols-4 gap-2">
        {TOTALS.map((k) => (
          <label key={k} className="flex flex-col gap-1">
            <span className="text-ink-soft text-xs capitalize">{k}</span>
            <input
              inputMode="decimal"
              value={head[k] ?? ""}
              onChange={(e) => setHead({ ...head, [k]: e.target.value })}
              className="num rounded-sm border border-rule px-2 py-1 text-right"
            />
          </label>
        ))}
      </div>
      <label className="flex flex-col gap-1">
        <span className="text-ink-soft text-xs">Notes printed on the invoice</span>
        <textarea
          rows={2}
          value={head.notes ?? ""}
          onChange={(e) => setHead({ ...head, notes: e.target.value })}
          className="rounded-sm border border-rule px-2 py-1"
        />
      </label>
      {submit.isError ? <ErrorState error={submit.error} /> : null}
      <div>
        <button
          type="submit"
          disabled={submit.isPending}
          className="rounded-sm bg-ink px-4 py-2 font-semibold text-white hover:bg-carbon disabled:opacity-60"
        >
          {submit.isPending ? "Saving" : "Save and match"}
        </button>
      </div>
    </form>
  );
}
