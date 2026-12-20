"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Persona } from "@/lib/types";

export function PersonaSwitcher() {
  const { username, setUsername, user } = useAuth();
  const personas = useQuery({
    queryKey: ["personas"],
    queryFn: () => api<Persona[]>("/api/auth/personas", { token: null }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="hidden text-ink-soft xl:inline">Signed in as</span>
      <select
        value={username}
        onChange={(e) => setUsername(e.target.value)}
        className="rounded-sm border border-rule bg-sheet px-2 py-1 font-semibold"
        aria-label="Persona"
        aria-describedby="persona-roles"
      >
        {(personas.data ?? (user ? [user] : [])).map((p) => (
          <option key={p.username} value={p.username}>
            {p.displayName}, {p.title}
          </option>
        ))}
      </select>
      <span id="persona-roles" className="sr-only">
        Demo personas. Each has different roles; the server enforces them.
      </span>
    </label>
  );
}
