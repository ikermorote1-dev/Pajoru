/**
 * NEXUS Ω TypeScript SDK.
 *
 * Every analytical endpoint returns a {@link Result}: a value with its epistemic status
 * (observed, calculated, estimated, hypothesis, simulated, unknown) and its provenance.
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
}

export type BarRow = [ts: number, open: number, high: number, low: number, close: number, volume: number];

export interface Job {
  id: string;
  type: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  message: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
}

export class NexusError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details: Record<string, unknown> = {},
    public readonly requestId: string | null = null,
  ) {
    super(`${status} ${code}: ${message}`);
    this.name = "NexusError";
  }
}

export interface ClientOptions {
  baseUrl?: string;
  apiKey?: string;
  fetch?: typeof fetch;
  /** Extra headers, e.g. the CSRF token when using a browser session cookie. */
  headers?: Record<string, string>;
  credentials?: RequestCredentials;
}

type Query = Record<string, string | number | boolean | null | undefined>;

export class NexusClient {
  readonly baseUrl: string;
  private readonly apiKey: string | undefined;
  private readonly fetchImpl: typeof fetch;
  private readonly headers: Record<string, string>;
  private readonly credentials: RequestCredentials | undefined;

  constructor(options: ClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/$/, "");
    this.apiKey = options.apiKey;
    this.fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.headers = options.headers ?? {};
    this.credentials = options.credentials;
  }

  private url(path: string, query?: Query): string {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(query ?? {})) {
      if (v !== undefined && v !== null) qs.set(k, String(v));
    }
    const q = qs.toString();
    return `${this.baseUrl}/api/v1${path}${q ? `?${q}` : ""}`;
  }

  async request<T>(method: string, path: string, opts: { query?: Query; body?: unknown } = {}): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json", ...this.headers };
    if (this.apiKey) headers.Authorization = `Bearer ${this.apiKey}`;
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    const resp = await this.fetchImpl(this.url(path, opts.query), {
      method,
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      credentials: this.credentials,
    });
    const text = await resp.text();
    const data: unknown = text ? safeJson(text) : null;
    if (!resp.ok) {
      const err = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown>; request_id?: string } } | null)?.error;
      throw new NexusError(resp.status, err?.code ?? "http_error", err?.message ?? text.slice(0, 300), err?.details ?? {}, err?.request_id ?? null);
    }
    return data as T;
  }

  get<T>(path: string, query?: Query): Promise<T> {
    return this.request<T>("GET", path, { query });
  }

  post<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>("POST", path, { body: body ?? {} });
  }

  // ------------------------------------------------------------------ jobs
  job(id: string): Promise<Job> {
    return this.get<Job>(`/jobs/${id}`);
  }

  async wait(id: string, { timeoutMs = 900_000, pollMs = 500 } = {}): Promise<Job> {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      const j = await this.job(id);
      if (j.status === "succeeded") return j;
      if (j.status === "failed" || j.status === "cancelled") throw new NexusError(500, "job_failed", j.error ?? j.status, { job_id: id });
      if (Date.now() > deadline) throw new NexusError(504, "job_timeout", `job ${id} still ${j.status}`);
      await new Promise((r) => setTimeout(r, pollMs));
    }
  }

  // ------------------------------------------------------------------ data
  async series(query: { kind?: string; synthetic?: boolean } = {}): Promise<Series[]> {
    return (await this.get<{ items: Series[] }>("/series", query)).items;
  }

  async bars(seriesId: number, query: { start?: string; end?: string; max_points?: number; limit?: number } = {}): Promise<BarRow[]> {
    return (await this.get<{ rows: BarRow[] }>(`/series/${seriesId}/bars`, query)).rows;
  }

  // ------------------------------------------------------------------ System 01 — Market DNA
  volatility(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/volatility`, query);
  }
  garch(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/garch`, query);
  }
  regimes(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/regimes`, query);
  }
  anomalies(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/anomalies`, query);
  }
  seasonality(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/seasonality`, query);
  }
  fingerprint(seriesId: number, query: Query = {}) {
    return this.get<Result>(`/dna/${seriesId}/fingerprint`, query);
  }
  correlation(seriesIds: number[], body: Record<string, unknown> = {}) {
    return this.post<Result>("/dna/correlation", { series_ids: seriesIds, ...body });
  }

  // ------------------------------------------------------------------ Systems 02–04
  network(seriesIds: number[], body: Record<string, unknown> = {}) {
    return this.post<Result>("/twin/network", { series_ids: seriesIds, ...body });
  }
  replaySession(body: { series_ids: number[]; start: string; end: string; lookback?: number; name?: string }) {
    return this.post<Record<string, unknown> & { id: string; start: number; end: number }>("/timemachine/sessions", body);
  }
  frame(sessionId: string, cursor: string | number) {
    return this.get<Record<string, unknown>>(`/timemachine/sessions/${sessionId}/frame`, { cursor: String(cursor) });
  }
  /** Server-driven playback. Browsers authenticate with the session cookie; Node passes ?api_key. */
  replaySocket(sessionId: string, WebSocketImpl: typeof WebSocket = globalThis.WebSocket): WebSocket {
    const base = this.baseUrl || (typeof location !== "undefined" ? location.origin : "");
    const url = new URL(`${base.replace(/^http/, "ws")}/api/v1/timemachine/sessions/${sessionId}/ws`);
    if (this.apiKey) url.searchParams.set("api_key", this.apiKey);
    return new WebSocketImpl(url.toString());
  }
  scenario(spec: Record<string, unknown>) {
    return this.post<Result>("/butterfly/scenario", spec);
  }

  // ------------------------------------------------------------------ Systems 05–09, 12
  async investigate(question: string, seriesIds?: number[]) {
    const ref = await this.post<{ id: string; poll: string }>("/investigations", { question, series_ids: seriesIds });
    await this.wait(ref.poll.split("/").pop() as string);
    return this.get<Record<string, unknown>>(`/investigations/${ref.id}`);
  }
  propChallenge(body: Record<string, unknown>) {
    return this.post<Result>("/risk/prop-challenge", body);
  }
  analyzeEquity(body: { equity: Array<[number | string, number]>; profile_id?: string; account_size?: number }) {
    return this.post<Result>("/risk/analyze-equity", body);
  }
  eventStudy(body: Record<string, unknown>) {
    return this.post<Result>("/events/study", body);
  }
  async experiment(spec: Record<string, unknown>, parentId?: string) {
    const ref = await this.post<{ id: string; poll: string }>("/quant/experiments", { spec, parent_id: parentId });
    await this.wait(ref.poll.split("/").pop() as string);
    return this.get<Record<string, unknown>>(`/quant/experiments/${ref.id}`);
  }
  async search(q: string) {
    return (await this.get<{ items: Array<Record<string, unknown>> }>("/memory/search", { q })).items;
  }
  async leaderboard() {
    return (await this.get<{ items: Array<Record<string, unknown>> }>("/network/leaderboard")).items;
  }
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
