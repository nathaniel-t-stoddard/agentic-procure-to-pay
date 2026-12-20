import type { Role, Status } from "./types";

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const compactMoney = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  notation: "compact",
  maximumFractionDigits: 1,
});

export function usd(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "–";
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? money.format(n) : String(value);
}

export function usdCompact(value: string | number): string {
  return compactMoney.format(typeof value === "number" ? value : Number(value));
}

export function pct(value: number, digits = 1): string {
  return `${(value * 100).toFixed(digits)}%`;
}

export function day(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso.length === 10 ? `${iso}T12:00:00Z` : iso);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function seconds(s: number): string {
  if (s < 60) return `${s.toFixed(1)} s`;
  if (s < 3600) return `${(s / 60).toFixed(1)} min`;
  if (s < 86400) return `${(s / 3600).toFixed(1)} h`;
  return `${(s / 86400).toFixed(1)} days`;
}

export const STATUS_LABEL: Record<Status, string> = {
  received: "Received",
  extracting: "Reading",
  matching: "Matching",
  needs_entry: "Needs entry",
  exception: "Exception",
  pending_approval: "Awaiting approval",
  on_hold: "On hold",
  approved: "Approved",
  posting: "Posting",
  posted: "Posted",
  rejected: "Rejected",
  failed: "Failed",
};

/** Which ink a status is stamped in. */
export type Ink = "carbon" | "paid" | "hold" | "stop" | "muted";
export const STATUS_INK: Record<Status, Ink> = {
  received: "muted",
  extracting: "muted",
  matching: "muted",
  needs_entry: "hold",
  exception: "hold",
  pending_approval: "carbon",
  on_hold: "hold",
  approved: "carbon",
  posting: "carbon",
  posted: "paid",
  rejected: "stop",
  failed: "stop",
};

export const COLUMN_LABEL: Record<string, string> = {
  inbox: "Arriving",
  needs_entry: "Needs entry",
  exception: "Exceptions",
  pending_approval: "Awaiting approval",
  on_hold: "On hold",
  approved: "Posting",
  posted: "Posted",
  rejected: "Rejected",
};

export const EXCEPTION_LABEL: Record<string, string> = {
  UNKNOWN_VENDOR: "Unknown vendor",
  DUPLICATE: "Duplicate",
  BANK_DETAILS_CHANGED: "Bank details changed",
  NO_PURCHASE_ORDER: "No PO",
  PO_NOT_FOUND: "PO not found",
  PRICE_VARIANCE: "Price variance",
  QUANTITY_VARIANCE: "Quantity variance",
  TAX_MISMATCH: "Tax mismatch",
  ARITHMETIC: "Totals don't add up",
};

export const FLAG_LABEL: Record<string, string> = {
  SUSPICIOUS_INSTRUCTIONS: "Instructions in invoice text",
  LOW_CONFIDENCE: "Low read confidence",
  VENDOR_INACTIVE: "Vendor inactive",
};

export const RESOLUTION_LABEL: Record<string, string> = {
  approve: "Approve the variance",
  route_to_buyer: "Ask the buyer to amend the PO",
  request_credit_memo: "Request a credit memo",
  hold_for_receipt: "Hold for the goods to arrive",
  reject_duplicate: "Reject as a duplicate",
  route_to_vendor_onboarding: "Send to vendor onboarding",
  hold_for_vendor_verification: "Verify the bank change",
  route_for_coding_approval: "Code it and route for approval",
  request_corrected_invoice: "Request a corrected invoice",
};

export const ROLE_LABEL: Record<Role, string> = {
  ap_clerk: "AP specialist",
  ap_manager: "AP manager",
  controller: "Controller",
  cfo: "CFO",
  buyer: "Buyer",
  admin: "Admin",
};

export const APPROVAL_KIND_LABEL: Record<string, string> = {
  payment: "Payment",
  coding: "GL coding",
  bank_change: "Bank change",
  price_change: "Price change",
};

export const FIELD_LABEL: Record<string, string> = {
  vendor_name: "Vendor",
  vendor_tax_id: "Tax ID",
  invoice_number: "Invoice number",
  invoice_date: "Invoice date",
  due_date: "Due date",
  payment_terms: "Terms",
  po_reference: "PO reference",
  subtotal: "Subtotal",
  tax: "Tax",
  shipping: "Shipping",
  total: "Total",
  remit_account: "Remit-to account",
  lines: "Line items",
};

export function humanize(value: string): string {
  const s = value.replace(/[_.]/g, " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}
