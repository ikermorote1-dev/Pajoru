"use client";

import { useCallback, useRef, useState } from "react";
import { api } from "./api";

/**
 * A MyFundedPerps API key typed into a page is sent to the server once, which keeps it in memory and returns
 * an opaque connection token (`mfpc_…`). The field is then cleared and every later request carries only the
 * token, as the MyFundedPerps developer guide asks: keep keys server-side, never in browser code.
 */
export const MFP_KEY_RE = /^fp_(test|live)_\S+$/;

export interface MfpConnection {
  /** what the user is typing; emptied once the key is held by the server */
  key: string;
  setKey: (v: string) => void;
  /** a key is typed or a connection is open */
  ready: boolean;
  connected: boolean;
  environment: string | null;
  /** the token to send as `api_key` (connects first when a key was typed) */
  credential: () => Promise<string>;
  /** forget the connection on the server and here */
  disconnect: () => void;
  placeholder: string;
}

export function useMfpConnection(): MfpConnection {
  const [key, setKey] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [environment, setEnvironment] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);

  const credential = useCallback(async () => {
    const typed = key.trim();
    if (MFP_KEY_RE.test(typed)) {
      const res = await api.post<{ connection: string; environment: string }>("/risk/mfp/connect", { api_key: typed });
      if (tokenRef.current) void api.post("/risk/mfp/disconnect", { connection: tokenRef.current }).catch(() => {});
      tokenRef.current = res.connection;
      setToken(res.connection);
      setEnvironment(res.environment);
      setKey("");
      return res.connection;
    }
    if (tokenRef.current) return tokenRef.current;
    throw new Error("Paste a MyFundedPerps API key (fp_test_… or fp_live_…)");
  }, [key]);

  const disconnect = useCallback(() => {
    const t = tokenRef.current;
    tokenRef.current = null;
    setToken(null);
    setEnvironment(null);
    if (t) void api.post("/risk/mfp/disconnect", { connection: t }).catch(() => {});
  }, []);

  return {
    key,
    setKey,
    ready: MFP_KEY_RE.test(key.trim()) || token !== null,
    connected: token !== null,
    environment,
    credential,
    disconnect,
    placeholder: token ? `Connected (${environment ?? "key"} held on the server)` : "fp_test_… or fp_live_…",
  };
}
