"use client";

import { createContext, type ReactNode, useCallback, useContext, useMemo, useState, useSyncExternalStore } from "react";
import { api } from "./api";

/**
 * One MyFundedPerps connection for the whole app. A key typed anywhere is sent to the server once, which keeps
 * it in memory and returns an opaque, expiring token (`mfpc_…`). Only the token is kept here, for this browser
 * tab (sessionStorage), so every page uses the same account without asking for the key again; the key itself
 * is never stored in the browser (MyFundedPerps developer guide: keep keys server-side).
 *
 * The demo connects to a recording of real sandbox responses, labelled with the time it was recorded.
 */
export const MFP_KEY_RE = /^fp_(test|live)_\S+$/;
const STORE = "pajoru.mfp";

interface Held { token: string; environment: string; demoRecordedAt: number | null }
interface Ctx {
  held: Held | null;
  connect: (key: string) => Promise<string>;
  connectDemo: () => Promise<string>;
  disconnect: () => void;
}

const MfpContext = createContext<Ctx | null>(null);

// A tiny external store: the token survives page changes and reloads in this tab, and every component reads the
// same value (server render: no connection).
let current: Held | null | undefined;
const listeners = new Set<() => void>();

function snapshot(): Held | null {
  if (current === undefined) {
    try {
      const raw = window.sessionStorage.getItem(STORE);
      current = raw ? (JSON.parse(raw) as Held) : null;
    } catch {
      current = null;
    }
  }
  return current;
}

function setStore(h: Held | null): void {
  current = h;
  try {
    if (h) window.sessionStorage.setItem(STORE, JSON.stringify(h));
    else window.sessionStorage.removeItem(STORE);
  } catch {
    /* private mode: the connection lasts until the page is closed */
  }
  listeners.forEach((l) => l());
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  const expired = () => setStore(null);
  window.addEventListener("pajoru:mfp-expired", expired);
  return () => {
    listeners.delete(l);
    window.removeEventListener("pajoru:mfp-expired", expired);
  };
}

export function MfpProvider({ children }: { children: ReactNode }) {
  const held = useSyncExternalStore(subscribe, snapshot, () => null);
  const save = setStore;

  const open = useCallback(async (apiKey: string) => {
    const res = await api.post<{ connection: string; environment: string; demo_recorded_at: number | null }>("/risk/mfp/connect", { api_key: apiKey });
    const previous = snapshot()?.token;
    save({ token: res.connection, environment: res.environment, demoRecordedAt: res.demo_recorded_at ?? null });
    if (previous) void api.post("/risk/mfp/disconnect", { connection: previous }).catch(() => {});
    return res.connection;
  }, [save]);

  const value = useMemo<Ctx>(() => ({
    held,
    connect: (key: string) => open(key.trim()),
    connectDemo: () => open("demo"),
    disconnect: () => {
      const t = snapshot()?.token;
      save(null);
      if (t) void api.post("/risk/mfp/disconnect", { connection: t }).catch(() => {});
    },
  }), [held, open, save]);

  return <MfpContext.Provider value={value}>{children}</MfpContext.Provider>;
}

export function useMfp(): Ctx {
  const ctx = useContext(MfpContext);
  if (!ctx) throw new Error("useMfp needs MfpProvider");
  return ctx;
}

export interface MfpConnection {
  /** what the user is typing on this page; emptied once the key is held by the server */
  key: string;
  setKey: (v: string) => void;
  /** a key is typed or a connection is open */
  ready: boolean;
  connected: boolean;
  environment: string | null;
  demoRecordedAt: number | null;
  /** the token to send as `api_key` (connects first when a key was typed) */
  credential: () => Promise<string>;
  disconnect: () => void;
  placeholder: string;
}

/** Page-level view of the shared connection: a local key field plus the app-wide token. */
export function useMfpConnection(): MfpConnection {
  const { held, connect, disconnect } = useMfp();
  const [key, setKey] = useState("");
  const credential = useCallback(async () => {
    const typed = key.trim();
    if (MFP_KEY_RE.test(typed)) {
      const token = await connect(typed);
      setKey("");
      return token;
    }
    if (held) return held.token;
    throw new Error("Connect a MyFundedPerps account first (an fp_test_… or fp_live_… key), or try the demo");
  }, [key, held, connect]);
  return {
    key,
    setKey,
    ready: MFP_KEY_RE.test(key.trim()) || held !== null,
    connected: held !== null,
    environment: held?.environment ?? null,
    demoRecordedAt: held?.demoRecordedAt ?? null,
    credential,
    disconnect,
    placeholder: held ? (held.demoRecordedAt ? "Demo connected (recorded sandbox account)" : `Connected (${held.environment} key held on the server)`) : "fp_test_… or fp_live_…",
  };
}
