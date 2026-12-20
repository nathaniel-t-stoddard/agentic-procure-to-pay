import { ConfidenceBar } from "@/components/ui/marks";
import { Section } from "@/components/ui/States";
import { FIELD_LABEL, humanize, usd } from "@/lib/format";
import type { Extraction } from "@/lib/types";

const FIELDS = [
  "vendor_name",
  "vendor_tax_id",
  "invoice_number",
  "invoice_date",
  "due_date",
  "payment_terms",
  "po_reference",
  "remit_account",
] as const;
const MONEY = ["subtotal", "tax", "shipping", "total"] as const;

export function ExtractedFields({ extraction }: { extraction: Extraction | null }) {
  if (!extraction?.invoice)
    return (
      <Section title="Extracted fields" id="fields">
        <p className="text-ink-soft text-sm">
          {extraction?.warnings[0] ?? "Nothing has been read from this document yet."}
        </p>
      </Section>
    );
  const inv = extraction.invoice;
  const conf = extraction.confidence;
  const method =
    extraction.method === "text_layer"
      ? "Read from the PDF's text layer"
      : extraction.method === "vision"
        ? "Read by Claude from the page image"
        : "Keyed in by a person";
  return (
    <Section
      title="Extracted fields"
      id="fields"
      aside={
        <span className="flex items-center gap-3 text-ink-soft text-xs">
          {method}
          <ConfidenceBar value={extraction.overall} />
        </span>
      }
    >
      <dl className="grid grid-cols-1 gap-x-6 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <div key={f} className="flex items-baseline justify-between gap-3 border-rule-soft border-b py-1.5">
            <dt className="shrink-0 text-ink-soft text-sm">{FIELD_LABEL[f]}</dt>
            <dd className="flex min-w-0 items-baseline gap-3 text-right">
              <span className="truncate font-medium text-sm">{inv[f] || "–"}</span>
              {conf[f] !== undefined ? <ConfidenceBar value={conf[f]} /> : null}
            </dd>
          </div>
        ))}
      </dl>
      <table className="mt-4 w-full text-sm">
        <caption className="sr-only">Line items as printed</caption>
        <thead>
          <tr className="border-ink border-b text-left text-ink-soft text-xs">
            <th className="py-1 font-semibold">Description</th>
            <th className="py-1 font-semibold">SKU</th>
            <th className="py-1 text-right font-semibold">Qty</th>
            <th className="py-1 text-right font-semibold">Unit price</th>
            <th className="py-1 text-right font-semibold">Amount</th>
          </tr>
        </thead>
        <tbody>
          {inv.lines.map((ln, i) => (
            <tr key={i} className="border-rule-soft border-b">
              <td className="py-1.5 pr-2">{ln.description}</td>
              <td className="py-1.5 pr-2 text-ink-soft">{ln.sku ?? "–"}</td>
              <td className="py-1.5 text-right">{ln.quantity}</td>
              <td className="py-1.5 text-right">{usd(ln.unit_price)}</td>
              <td className="py-1.5 text-right">{usd(ln.amount)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          {MONEY.map((m) => (
            <tr key={m} className={m === "total" ? "font-bold" : ""}>
              <td colSpan={4} className="pt-1 text-right text-ink-soft">
                {FIELD_LABEL[m]}
              </td>
              <td className="pt-1 text-right">{usd(inv[m])}</td>
            </tr>
          ))}
        </tfoot>
      </table>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {Object.entries(extraction.checks).map(([k, ok]) => (
          <li key={k} className={ok ? "text-paid" : "font-semibold text-stop"}>
            {ok ? "✓" : "✗"} {humanize(k)}
          </li>
        ))}
      </ul>
      {inv.notes ? (
        <div className="mt-3 rounded-sm border border-rule border-dashed bg-paper/60 p-2.5 text-sm">
          <p className="mb-1 font-semibold text-ink-soft text-xs">
            Notes printed on the invoice (vendor text, untrusted)
          </p>
          <p className="whitespace-pre-wrap">{inv.notes}</p>
        </div>
      ) : null}
      {extraction.warnings.length ? (
        <ul className="mt-2 list-disc pl-5 text-hold text-xs">
          {extraction.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
    </Section>
  );
}
