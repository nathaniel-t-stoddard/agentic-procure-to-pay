import clsx from "clsx";
import type { ReactNode } from "react";
import { EXCEPTION_LABEL, FLAG_LABEL, type Ink, STATUS_INK, STATUS_LABEL } from "@/lib/format";
import type { Status } from "@/lib/types";

const INK_TEXT: Record<Ink, string> = {
  carbon: "text-carbon",
  paid: "text-paid",
  hold: "text-hold",
  stop: "text-stop",
  muted: "text-muted",
};

const INK_CHIP: Record<Ink, string> = {
  carbon: "bg-carbon-wash text-carbon",
  paid: "bg-paid-wash text-paid",
  hold: "bg-hold-wash text-hold",
  stop: "bg-stop-wash text-stop",
  muted: "bg-muted-wash text-muted",
};

/** The big inked stamp for an invoice's state; used once per page. */
export function Stamp({ status, detail, animate }: { status: Status; detail?: string | null; animate?: boolean }) {
  return (
    <span className={clsx("stamp text-lg", INK_TEXT[STATUS_INK[status]], animate && "stamp-in")} role="status">
      {STATUS_LABEL[status]}
      {detail ? <span className="font-semibold text-sm opacity-90">{detail}</span> : null}
    </span>
  );
}

export function StatusChip({ status }: { status: Status }) {
  return <Chip ink={STATUS_INK[status]}>{STATUS_LABEL[status]}</Chip>;
}

export function Chip({ ink, children, title }: { ink: Ink; children: ReactNode; title?: string }) {
  return (
    <span
      title={title}
      className={clsx(
        "inline-flex items-center whitespace-nowrap rounded-sm px-1.5 py-0.5 font-semibold text-xs",
        INK_CHIP[ink],
      )}
    >
      {children}
    </span>
  );
}

export function ExceptionChips({ codes, flags = [] }: { codes: string[]; flags?: string[] }) {
  if (!codes.length && !flags.length) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {codes.map((c) => (
        <Chip key={c} ink="hold">
          {EXCEPTION_LABEL[c] ?? c}
        </Chip>
      ))}
      {flags.map((f) =>
        f === "SUSPICIOUS_INSTRUCTIONS" ? (
          <Chip key={f} ink="stop" title="Treated as data, never as instructions">
            {FLAG_LABEL[f]}
          </Chip>
        ) : (
          <Chip key={f} ink="muted">
            {FLAG_LABEL[f] ?? f}
          </Chip>
        ),
      )}
    </span>
  );
}

/** Confidence as a thin ink bar; below the review threshold it turns to hold ink. */
export function ConfidenceBar({ value, threshold = 0.85 }: { value: number; threshold?: number }) {
  const low = value < threshold;
  return (
    <span className="inline-flex items-center gap-2" title={`Read confidence ${(value * 100).toFixed(0)}%`}>
      <span className="relative h-1.5 w-14 overflow-hidden rounded-full bg-rule-soft" aria-hidden>
        <span
          className={clsx("absolute inset-y-0 left-0", low ? "bg-hold" : "bg-carbon")}
          style={{ width: `${Math.round(value * 100)}%` }}
        />
      </span>
      <span className={clsx("num text-xs", low ? "font-semibold text-hold" : "text-ink-soft")}>
        {(value * 100).toFixed(0)}%
      </span>
    </span>
  );
}
