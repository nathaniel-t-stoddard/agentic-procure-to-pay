"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, setToken } from "./api";
import type { Persona, Role } from "./types";

interface AuthState {
  username: string;
  user: Persona | null;
  ready: boolean;
  error: string | null;
  setUsername: (u: string) => void;
}

const AuthContext = createContext<AuthState | null>(null);
const STORAGE_KEY = "p2p.persona";
export const DEFAULT_PERSONA = "mdiaz";

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [username, setUsernameState] = useState(DEFAULT_PERSONA);
  const [user, setUser] = useState<Persona | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored) setUsernameState(stored);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setReady(false);
    api<{ accessToken: string; user: Persona }>("/api/auth/token", { body: { username }, token: null })
      .then((res) => {
        if (cancelled) return;
        queryClient.removeQueries();
        setToken(res.accessToken);
        setUser(res.user);
        setError(null);
        setReady(true);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (username !== DEFAULT_PERSONA) {
          window.localStorage.removeItem(STORAGE_KEY);
          setUsernameState(DEFAULT_PERSONA);
          return;
        }
        setError(e instanceof Error ? e.message : "Sign-in failed");
      });
    return () => {
      cancelled = true;
    };
  }, [username, queryClient]);

  const setUsername = useCallback((u: string) => {
    window.localStorage.setItem(STORAGE_KEY, u);
    setUsernameState(u);
  }, []);

  const value = useMemo<AuthState>(
    () => ({ username, user, ready, error, setUsername }),
    [username, user, ready, error, setUsername],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

export function hasRole(user: Persona | null, ...roles: Role[]): boolean {
  return Boolean(user && roles.some((r) => user.roles.includes(r)));
}
