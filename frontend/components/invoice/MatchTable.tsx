import clsx from "clsx";
import { Section } from "@/components/ui/States";
import { EXCEPTION_LABEL, usd } from "@/lib/format";
import type { MatchResult } from "@/lib/types";

const LINE_STATUS: Record<string, { label: string; cls: string }> = {
  ok: { label: "Matches", cls: "text-paid" },
  price: { label: "Price", cls: "text-hold font-semibold" },
  quantity: { label: "Quantity", cls: "text-hold font-semibold" },
  price_quantity: { label: "Price and qty", cls: "text-hold font-semibold" },
  unmatched: { label: "Not on PO", cls: "text-stop font-semibold" },
};

export function MatchTable({ match }: { match: MatchResult }) {
  const how =
    match.vendor_match === "tax_id"
      ? "matched by tax ID"
      : match.vendor_match === "name"
        ? "matched by name"
        : "not in the vendor master";
  return (
    <Section
      title="Three-way match"
      id="match"
      aside={
        <span className="text-ink-soft text-xs">
          Vendor {match.vendor_id ?? "unknown"}, {how}
          {match.po_number ? `. PO ${match.po_number}` : ""}
        </span>
      }
    >
      {match.exceptions.length ? (
        <ul className="mb-3 flex flex-col gap-1.5">
          {match.exceptions.map((e) => (
            <li key={e.code} className="rounded-sm border-hold border-l-4 bg-hold-wash px-3 py-2 text-sm">
              <span className="font-semibold">{EXCEPTION_LABEL[e.code] ?? e.code}. </span>
              {e.message}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-3 text-paid text-sm">Invoice, PO and receipts agree within tolerance.</p>
      )}
      {match.lines.length ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] text-sm">
            <caption className="sr-only">Each invoice line against its PO line and receipts</caption>
            <thead>
              <tr className="border-ink border-b text-left text-ink-soft text-xs">
                <th className="py-1 font-semibold">Line</th>
                <th className="py-1 text-right font-semibold">Billed</th>
                <th className="py-1 text-right font-semibold">PO price</th>
                <th className="py-1 text-right font-semibold">Billed qty</th>
                <th className="py-1 text-right font-semibold">Received</th>
                <th className="py-1 text-right font-semibold">Billed before</th>
                <th className="py-1 pl-3 font-semibold">Result</th>
              </tr>
            </thead>
            <tbody>
              {match.lines.map((ln) => {
                const s = LINE_STATUS[ln.status] ?? { label: ln.status, cls: "" };
                return (
                  <tr key={ln.invoice_line} className="border-rule-soft border-b">
                    <td className="max-w-[200px] truncate py-1.5 pr-2" title={ln.description}>
                      {ln.invoice_line}. {ln.description}
                    </td>
                    <td className={clsx("py-1.5 text-right", ln.status.includes("price") && "font-semibold text-hold")}>
                      {usd(ln.billed_price)}
                    </td>
                    <td className="py-1.5 text-right">{usd(ln.po_price)}</td>
                    <td className="py-1.5 text-right">{ln.billed_qty}</td>
                    <td className="py-1.5 text-right">
                      {ln.received_qty ?? "–"}
                      {Number(ln.in_transit_qty) > 0 ? (
                        <span className="block text-carbon text-xs">+{ln.in_transit_qty} in transit</span>
                      ) : null}
                    </td>
                    <td className="py-1.5 text-right">{ln.previously_billed_qty}</td>
                    <td className={clsx("py-1.5 pl-3", s.cls)}>
                      {s.label}
                      {ln.price_variance_pct ? (
                        <span className="num ml-1 text-xs">
                          {ln.price_variance_pct > 0 ? "+" : ""}
                          {ln.price_variance_pct.toFixed(1)}%
                        </span>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {match.expected_tax ? (
        <p className="mt-2 text-ink-soft text-xs">Tax expected under policy: {usd(match.expected_tax)}</p>
      ) : null}
    </Section>
  );
}
