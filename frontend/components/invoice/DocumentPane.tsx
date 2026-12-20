"use client";

import { useEffect, useState } from "react";
import { blobUrl } from "@/lib/api";

export function DocumentPane({ invoiceId, filename }: { invoiceId: string; filename?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    let made: string | null = null;
    blobUrl(`/api/invoices/${invoiceId}/document`, ctrl.signal)
      .then((u) => {
        made = u;
        setUrl(u);
      })
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "Couldn't load the document");
      });
    return () => {
      ctrl.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [invoiceId]);
  return (
    <div className="lg:sticky lg:top-4 lg:self-start">
      <div className="flex items-baseline justify-between pb-1.5 text-sm">
        <span className="font-semibold">The document as received</span>
        <span className="text-ink-soft text-xs">
          {filename && /^INV-\d+\.pdf$/.test(filename) && filename !== `${invoiceId}.pdf`
            ? `Same file as ${filename.replace(/\.pdf$/, "")}: the vendor sent it again`
            : filename}
        </span>
      </div>
      <div className="h-[78vh] overflow-hidden rounded-sm border border-rule bg-sheet shadow-[0_1px_0_var(--color-rule)]">
        {url ? (
          <iframe src={`${url}#view=FitH`} title={`Invoice document ${invoiceId}`} className="h-full w-full" />
        ) : (
          <p className="p-4 text-ink-soft text-sm">{error ?? "Loading the PDF…"}</p>
        )}
      </div>
    </div>
  );
}
