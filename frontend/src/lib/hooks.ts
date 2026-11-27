"use client";

import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { api, type Series } from "./api";

export interface Me {
  kind: "user" | "api_key" | "anonymous";
  user_id: string | null;
  email: string | null;
  role: string | null;
  scopes: string[];
  registration_open?: boolean;
}

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/auth/me"), staleTime: 60_000, retry: false });
}

/**
 * Who is calling. `signedIn` gates queries for private resources (investigations, experiments, memory),
 * so anonymous visitors of a public read-only deployment see a sign-in prompt instead of 401 errors.
 */
export function useAuth() {
  const me = useMe();
  const kind = me.data?.kind;
  return {
    me,
    checked: !me.isLoading,
    signedIn: kind === "user" || kind === "api_key",
    canResearch: (me.data?.scopes ?? []).includes("research"),
    registrationOpen: me.data?.registration_open ?? false,
  };
}

export function useSeries(kind: "ohlcv" | "funding" = "ohlcv") {
  return useQuery({
    queryKey: ["series", kind],
    queryFn: async () => (await api.get<{ items: Series[] }>("/series", { kind })).items,
    staleTime: 60_000,
  });
}

/** Per-viewer convenience state (selected series, tabs). Storage may be unavailable: always fall back. */
export function usePersistentState<T>(key: string, initial: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(initial);
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(`nexus:${key}`);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- hydrate from storage once, after mount
      if (raw !== null) setValue(JSON.parse(raw) as T);
    } catch {
      /* storage blocked: keep the initial value */
    }
  }, [key]);
  const set = useCallback(
    (v: T) => {
      setValue(v);
      try {
        window.localStorage.setItem(`nexus:${key}`, JSON.stringify(v));
      } catch {
        /* ignore */
      }
    },
    [key],
  );
  return [value, set];
}

/** Choose a sensible default series: prefer real BTC, then any real series, then synthetic BTC. */
export function defaultSeries(items: Series[] | undefined): Series | undefined {
  if (!items?.length) return undefined;
  const real = items.filter((s) => !s.synthetic);
  return (
    real.find((s) => s.symbol.startsWith("BTC")) ??
    real[0] ??
    items.find((s) => s.symbol === "SYN-BTC") ??
    items[0]
  );
}
