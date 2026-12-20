"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { QueueItem } from "@/lib/types";
import { PersonaSwitcher } from "./PersonaSwitcher";

const NAV = [
  { href: "/", label: "Invoices" },
  { href: "/approvals", label: "Approvals" },
  { href: "/dashboard", label: "Dashboard" },
  { href: "/audit", label: "Audit log" },
  { href: "/evaluation", label: "Evaluation" },
];

export function AppShell({ children }: { children: ReactNode }) {
  const { error, ready, username } = useAuth();
  const pathname = usePathname();
  const queue = useQuery({
    queryKey: ["approvals", username],
    queryFn: () => api<QueueItem[]>("/api/approvals"),
    enabled: ready,
    refetchInterval: 15_000,
  });
  const active = (href: string) =>
    href === "/" ? pathname === "/" || pathname.startsWith("/invoices") : pathname.startsWith(href);
  const waiting = queue.data?.length ?? 0;
  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:bg-sheet">
        Skip to content
      </a>
      <header className="border-ink border-b-2 bg-sheet">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-x-8 gap-y-2 px-5 py-2.5">
          <Link href="/" className="flex items-baseline gap-2">
            <span className="font-extrabold text-lg tracking-tight">Larkspur Payables</span>
            <span className="hidden text-ink-soft text-xs 2xl:inline">Larkspur Components, Inc.</span>
          </Link>
          <nav aria-label="Main" className="flex flex-1 flex-wrap gap-1">
            {NAV.map((n) => (
              <Link
                key={n.href}
                href={n.href}
                aria-current={active(n.href) ? "page" : undefined}
                className={clsx(
                  "flex items-center gap-1.5 rounded-sm px-2.5 py-1.5 text-sm",
                  active(n.href) ? "bg-paper font-semibold text-ink" : "text-ink-soft hover:text-ink",
                )}
              >
                {n.label}
                {n.href === "/approvals" && waiting > 0 ? (
                  <span className="num rounded-full bg-carbon px-1.5 font-bold text-[11px] text-white">{waiting}</span>
                ) : null}
              </Link>
            ))}
          </nav>
          <PersonaSwitcher />
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-[1500px] flex-1 px-5 py-6">
        {error ? (
          <p className="rounded-sm border border-stop/40 bg-stop-wash p-4 text-sm text-stop" role="alert">
            Can't reach the API: {error}. Start the stack with <code>make up</code>.
          </p>
        ) : (
          children
        )}
      </main>
      <footer className="mx-auto w-full max-w-[1500px] px-5 pb-5 text-ink-soft text-xs">
        Larkspur Components and every vendor, invoice and bank account here are synthetic. Tax IDs start with 00-, bank
        accounts with SYN, and addresses use .example domains.
      </footer>
    </div>
  );
}
