/**
 * Same-origin API client. Browser sessions use the httpOnly session cookie set by the API;
 * unsafe methods send the CSRF token read from the `nexus_csrf` cookie (double-submit).
 */

export type EpistemicStatus = "observed" | "calculated" | "estimated" | "hypothesis" | "simulated" | "unknown";

export interface Provenance {
  method_id: string;
  method: string;
  parameters: Record<string, unknown>;
  data_snapshots: string[];
  assumptions: string[];
  limitations: string[];
  references: string[];
  seed: number | null;
  engine_version: string;
  computed_at: number;
}

export interface Uncertainty {
  kind: string;
  level?: number | null;
  low?: number | null;
  high?: number | null;
  standard_error?: number | null;
  note?: string | null;
}

export interface Result<T = Record<string, unknown>> {
  status: EpistemicStatus;
  value: T;
  provenance: Provenance;
  uncertainty: Uncertainty | null;
  warnings: string[];
}

export interface Series {
  id: number;
  key: string;
  provider: string;
  provider_name: string;
  symbol: string;
  kind: "ohlcv" | "funding";
  resolution: string;
  synthetic: boolean;
  license: string;
  update_frequency: string;
  rows: number;
  missing_rows: number | null;
  quality_score: number | null;
  first: string | null;
  last: string | null;
  first_ts: number | null;
  last_ts: number | null;
}

export interface Job {
  id: string;
  type: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  message: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details: Record<string, unknown> = {},
    public readonly requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function csrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const m = document.cookie.match(/(?:^|;\s*)nexus_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

type Query = Record<string, string | number | boolean | null | undefined>;

export function buildUrl(path: string, query?: Query): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  const q = qs.toString();
  return `/api/v1${path}${q ? `?${q}` : ""}`;
}

export async function request<T>(method: string, path: string, opts: { query?: Query; body?: unknown; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    const csrf = csrfToken();
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const resp = await fetch(buildUrl(path, opts.query), { method, headers, body, credentials: "same-origin" });
  const text = await resp.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!resp.ok) {
    const err = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown>; request_id?: string } })?.error;
    if (typeof window !== "undefined" && err?.message?.includes("MyFundedPerps connection has expired")) {
      window.dispatchEvent(new Event("pajoru:mfp-expired")); // the shared connection is gone: forget its token
    }
    throw new ApiError(resp.status, err?.code ?? "http_error", err?.message ?? `HTTP ${resp.status}`, err?.details ?? {}, err?.request_id ?? null);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, query?: Query) => request<T>("GET", path, { query }),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, { body: body ?? {} }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body: body ?? {} }),
  delete: <T>(path: string) => request<T>("DELETE", path),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, { form }),
};

export async function waitForJob(jobId: string, onProgress?: (j: Job) => void, timeoutMs = 900_000): Promise<Job> {
  const deadline = Date.now() + timeoutMs;
  let delay = 400;
  for (;;) {
    const j = await api.get<Job>(`/jobs/${jobId}`);
    onProgress?.(j);
    if (j.status === "succeeded") return j;
    if (j.status === "failed" || j.status === "cancelled") throw new ApiError(500, "job_failed", j.error ?? `job ${j.status}`);
    if (Date.now() > deadline) throw new ApiError(504, "job_timeout", "the job did not finish in time");
    await new Promise((r) => setTimeout(r, delay));
    delay = Math.min(2000, delay * 1.3);
  }
}
