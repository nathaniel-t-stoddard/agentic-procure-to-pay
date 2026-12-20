export type Role = "ap_clerk" | "ap_manager" | "controller" | "cfo" | "buyer" | "admin";

export interface Persona {
  username: string;
  displayName: string;
  title: string;
  roles: Role[];
}

export type Status =
  | "received"
  | "extracting"
  | "matching"
  | "needs_entry"
  | "exception"
  | "pending_approval"
  | "on_hold"
  | "approved"
  | "posting"
  | "posted"
  | "rejected"
  | "failed";

export interface InvoiceSummary {
  id: string;
  status: Status;
  vendorId: string | null;
  vendorName: string | null;
  invoiceNumber: string | null;
  invoiceDate: string | null;
  total: string | null;
  currency: string;
  poNumber: string | null;
  exceptions: string[];
  flags: string[];
  confidence: number | null;
  extractionMethod: string | null;
  resolution: string | null;
  holdReason: string | null;
  straightThrough: boolean;
  receivedOn: string;
  receivedAt: string;
  updatedAt: string;
  postedAt: string | null;
  erpDocument: string | null;
  agentResolution: string | null;
  pendingRole: Role | null;
}

export interface BoardColumn {
  key: string;
  statuses: Status[];
  count: number;
}

export interface Board {
  items: InvoiceSummary[];
  columns: BoardColumn[];
}

export interface ExtractedLine {
  description: string;
  sku: string | null;
  quantity: string;
  unit_price: string;
  amount: string;
}

export interface ExtractedInvoice {
  vendor_name: string;
  vendor_tax_id: string | null;
  vendor_email: string | null;
  vendor_address?: string[];
  invoice_number: string;
  invoice_date: string;
  due_date: string | null;
  payment_terms: string | null;
  po_reference: string | null;
  lines: ExtractedLine[];
  subtotal: string;
  tax: string;
  shipping: string;
  total: string;
  currency: string;
  remit_bank_name: string | null;
  remit_account: string | null;
  notes: string;
}

export interface Extraction {
  method: string;
  invoice: ExtractedInvoice | null;
  confidence: Record<string, number>;
  overall: number;
  checks: Record<string, boolean>;
  warnings: string[];
}

export interface LineMatch {
  invoice_line: number;
  po_line: number | null;
  description: string;
  billed_qty: string;
  billed_price: string;
  po_qty: string | null;
  po_price: string | null;
  received_qty: string | null;
  in_transit_qty: string;
  previously_billed_qty: string;
  price_variance_pct: number | null;
  status: string;
}

export interface MatchException {
  code: string;
  message: string;
  evidence: Record<string, unknown>;
}

export interface MatchResult {
  vendor_id: string | null;
  vendor_name: string | null;
  vendor_match: string;
  po_number: string | null;
  three_way: boolean;
  lines: LineMatch[];
  exceptions: MatchException[];
  flags: string[];
  expected_tax: string | null;
  duplicate_of: string | null;
}

export interface TraceEntry {
  type: "tool" | "text" | "note";
  name?: string;
  access?: "read" | "propose";
  input?: Record<string, unknown>;
  output?: unknown;
  error?: boolean;
  ms?: number;
  text?: string;
}

export interface EmailDraft {
  to: string;
  subject: string;
  body: string;
  recipient: string;
}

export interface CodingLine {
  gl_account: string;
  cost_center: string;
  amount: string;
  memo: string;
}

export interface Proposal {
  resolution: string;
  rationale: string;
  evidence: string[];
  confidence: "low" | "medium" | "high";
  drafts: EmailDraft[];
  coding: CodingLine[] | null;
}

export interface Guard {
  overridden: boolean;
  reason: string | null;
  proposed: string | null;
  final: string | null;
  suspiciousText?: string[];
}

export interface AgentRun {
  id: number;
  mode: "llm" | "playbook" | "mcp";
  status: string;
  resolution: string | null;
  proposal: Proposal | null;
  trace: TraceEntry[];
  guard: Guard;
  usage?: Record<string, number> | null;
  note?: string | null;
  createdAt?: string;
}

export interface Approval {
  id: number;
  invoiceId: string;
  kind: "payment" | "coding" | "bank_change" | "price_change";
  step: number;
  requiredRole: Role;
  status: "pending" | "approved" | "rejected" | "cancelled";
  decidedBy: string | null;
  decidedAt: string | null;
  comment: string | null;
  createdAt: string;
}

export interface QueueItem extends Approval {
  vendorName: string | null;
  total: string | null;
  invoiceNumber: string | null;
  exceptions: string[];
  flags: string[];
  invoiceStatus: Status;
  resolution: string | null;
  holdReason: string | null;
}

export interface AuditEvent {
  id: number;
  at: string;
  actor: string;
  action: string;
  invoiceId?: string | null;
  details: Record<string, unknown>;
  hash?: string;
}

export interface JobRow {
  id: number;
  kind: string;
  status: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  run_after: string;
  finished_at: string | null;
}

export interface OutboxRow {
  id: number;
  topic: "email" | "slack";
  payload: Record<string, unknown>;
  status: string;
  attempts: number;
  created_at: string;
  sent_at: string | null;
}

export interface ResolutionOption {
  value: string;
  help: string;
}

export interface InvoiceDetail extends InvoiceSummary {
  dueDate: string | null;
  document: { filename: string; sizeBytes: number; hasText: boolean; sha256: string } | null;
  extraction: Extraction | null;
  match: MatchResult | null;
  agentRuns: AgentRun[];
  approvals: Approval[];
  events: AuditEvent[];
  jobs: JobRow[];
  outbox: OutboxRow[];
  allowedResolutions: ResolutionOption[];
  version: number;
}

export interface Policy {
  version: string;
  taxRate: string;
  straightThroughLimit: string;
  tolerance: Record<string, string>;
  approvalBands: { upTo: string | null; roles: Role[] }[];
  bankChangeApprovers: Role[];
  straightThroughRequires: string[];
  chartOfAccounts: Record<string, string>;
  costCenters: Record<string, string>;
  resolutions: ResolutionOption[];
}

export interface Dashboard {
  byStatus: Partial<Record<Status, number>>;
  invoices: number;
  straightThrough: number;
  stpRate: number;
  posted: number;
  postedValue: string;
  openValue: string;
  cycleSeconds: { straightThrough: boolean; p50: number; p90: number; count: number }[];
  exceptions: { code: string; count: number }[];
  agent: {
    runs: number;
    llm: number;
    playbook: number;
    guardOverrides: number;
    decisions: number;
    acceptedAsProposed: number;
  };
  jobs: Record<string, number>;
  outbox: Record<string, number>;
  pendingApprovals: Partial<Record<Role, number>>;
  daily: { day: string; received: number; posted: number }[];
  llmMode: string;
}

export interface Notification {
  id: number;
  topic: "email" | "slack";
  invoiceId: string | null;
  payload: Record<string, unknown>;
  status: string;
  attempts: number;
  createdAt: string;
  sentAt: string | null;
}

export interface AuditVerify {
  rows: number;
  broken: number;
  intact: boolean;
  firstBreak: number | null;
}
