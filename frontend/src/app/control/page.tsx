"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Bars } from "@/components/charts";
import { ErrorState, Grid, PageHeader, Panel, Skeleton, Stat, StatusPill, Table, Tabs } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { ago, date, num } from "@/lib/format";

interface Status { status: string; checks: Record<string, boolean>; version: string; uptime_s: number; database: { dialect: string; timescaledb: boolean }; redis: { configured: boolean; ok?: boolean }; workers: Array<{ id: string; hostname: string; last_seen_at: number; jobs_done: number; current_job: string | null }>; jobs: Record<string, number>; cache: { items: number; hits: number; misses: number }; llm_providers: string[] }
interface Source { series_id: number; key: string; provider: string; symbol: string; kind: string; rows: number; last: string | null; freshness: string; quality_score: number | null; synthetic: boolean; last_ingestion: { status: string; checksums_verified: number; sources: number; error: string | null } | null }
interface Model { key: string; method_id: string; status: string; last_fit_at: number; details: Record<string, unknown> }

function useAdminQuery<T>(key: string, path: string, enabled: boolean) {
  return useQuery({ queryKey: ["control", key], queryFn: () => api.get<T>(path), enabled, retry: false, refetchInterval: enabled ? 15_000 : false });
}

const freshTone = (f: string) => (f === "fresh" || f === "static" ? "good" : f === "stale" ? "warning" : f === "outdated" ? "critical" : "neutral") as "good" | "warning" | "critical" | "neutral";

export default function ControlCenter() {
  const [tab, setTab] = useState<"data" | "models" | "jobs" | "audit" | "errors" | "usage" | "users">("data");
  const status = useQuery({ queryKey: ["control-status"], queryFn: () => api.get<Status>("/control/status"), refetchInterval: 10_000 });
  const sources = useQuery({ queryKey: ["control-sources"], queryFn: async () => (await api.get<{ items: Source[] }>("/control/data-sources")).items });
  const models = useQuery({ queryKey: ["control-models"], queryFn: async () => (await api.get<{ items: Model[] }>("/control/models")).items });
  const jobs = useAdminQuery<{ items: Array<Record<string, unknown>> }>("jobs", "/control/jobs", tab === "jobs");
  const audit = useAdminQuery<{ items: Array<Record<string, unknown>> }>("audit", "/control/audit", tab === "audit");
  const errors = useAdminQuery<{ items: Array<Record<string, unknown>> }>("errors", "/control/errors", tab === "errors");
  const usage = useAdminQuery<{ requests: number; status_classes: Record<string, number>; routes: Array<{ method: string; route: string; requests: number; p50_ms: number; p95_ms: number }> }>("usage", "/control/usage", tab === "usage");
  const users = useAdminQuery<{ items: Array<{ id: string; email: string; role: string; is_active: boolean; jobs: number; created_at: number }> }>("users", "/control/users", tab === "users");
  const s = status.data;
  const adminError = (e: unknown) => (e instanceof ApiError && (e.status === 401 || e.status === 403) ? <p className="text-xs text-ink-3">Admin role required for this section.</p> : <ErrorState error={e} />);

  return (
    <div>
      <PageHeader system="System 11 · Nexus Control Center" title="Is everything healthy?"
        lede="Dependency checks, data freshness, model convergence, the job queue, the audit trail of every mutating request, grouped errors and API usage — the operational truth behind the research." />
      {status.isLoading ? <Skeleton h={100} /> : status.isError ? <ErrorState error={status.error} /> : s ? (
        <Grid cols={4} className="mb-4">
          <Stat label="Overall" value={<StatusPill tone={s.status === "ok" ? "good" : s.status === "degraded" ? "warning" : "critical"}>{s.status}</StatusPill>} hint={`v${s.version} · up ${num(s.uptime_s / 3600, 1)} h`} />
          <Stat label="Database" value={s.database.dialect} hint={s.database.timescaledb ? "TimescaleDB hypertables" : "plain tables"} />
          <Stat label="Workers" value={s.workers.length} tone={s.workers.length ? "good" : "warning"} hint={s.workers[0] ? `last beat ${ago(s.workers[0].last_seen_at)}` : "no worker heartbeat"} />
          <Stat label="Job queue" value={num(s.jobs.queued ?? 0, 0)} hint={`${s.jobs.running ?? 0} running · ${s.jobs.failed ?? 0} failed · ${s.jobs.succeeded ?? 0} done`} />
        </Grid>
      ) : null}
      {s ? (
        <Panel className="mb-4"><div className="flex flex-wrap gap-2">{Object.entries(s.checks).map(([k, ok]) => <StatusPill key={k} tone={ok ? "good" : "critical"}>{k.replace(/_/g, " ")}</StatusPill>)}
          <StatusPill tone="neutral">redis {s.redis.configured ? (s.redis.ok ? "ok" : "down") : "not configured (in-memory limits)"}</StatusPill>
          <StatusPill tone="neutral">LLM chain: {s.llm_providers.join(" → ")}</StatusPill>
          <StatusPill tone="neutral">cache {s.cache.items} items · {s.cache.hits} hits</StatusPill></div></Panel>
      ) : null}
      <div className="mb-4"><Tabs value={tab} onChange={setTab} tabs={[{ id: "data", label: "Data sources" }, { id: "models", label: "Model health" }, { id: "jobs", label: "Jobs" }, { id: "audit", label: "Audit" }, { id: "errors", label: "Errors" }, { id: "usage", label: "Usage" }, { id: "users", label: "Users" }]} /></div>
      {tab === "data" ? (
        <Panel title="Data sources" subtitle="Freshness against each series' resolution; checksum verification of the last ingestion">
          {sources.isLoading ? <Skeleton h={200} /> : sources.isError ? <ErrorState error={sources.error} /> : (
            <Table dense head={["Series", "Provider", "Rows", "Last bar", "Freshness", "Quality", "Last ingestion"]} rows={(sources.data ?? []).map((d) => [
              <span key="k" className="font-mono text-[11px] text-ink">{d.symbol} · {d.kind}</span>, d.provider, num(d.rows, 0), d.last?.slice(0, 16) ?? "—",
              <StatusPill key="f" tone={freshTone(d.freshness)}>{d.freshness}</StatusPill>, d.quality_score ?? "—",
              d.last_ingestion ? (d.synthetic ? `${d.last_ingestion.status} · generated (seeded, no archive to verify)` : `${d.last_ingestion.status} · ${d.last_ingestion.checksums_verified}/${d.last_ingestion.sources} archives SHA-256 verified`) : "—",
            ])} />
          )}
        </Panel>
      ) : null}
      {tab === "models" ? (
        <Panel title="Model health" subtitle="Every GARCH and HMM fit records convergence; degraded fits are flagged, not hidden">
          {models.isLoading ? <Skeleton h={160} /> : (
            <Table dense head={["Model", "Method", "Status", "Fitted", "Details"]} rows={(models.data ?? []).map((m) => [
              <span key="k" className="font-mono text-[11px]">{m.key.split(":").slice(1, 3).join(":")}</span>, m.method_id,
              <StatusPill key="s" tone={m.status === "ok" ? "good" : m.status === "degraded" ? "warning" : "critical"}>{m.status}</StatusPill>, ago(m.last_fit_at),
              <span key="d" className="font-mono text-[10px]">{Object.entries(m.details).filter(([k]) => k !== "snapshot").map(([k, v]) => `${k}=${typeof v === "number" ? num(v, 3) : String(v)}`).join(" ")}</span>,
            ])} empty="No fits recorded yet — open Market DNA" />
          )}
        </Panel>
      ) : null}
      {tab === "jobs" ? <Panel title="Jobs">{jobs.isError ? adminError(jobs.error) : jobs.isLoading ? <Skeleton h={160} /> : (
        <Table dense head={["Job", "Type", "Status", "Attempts", "Created", "Duration", "Error"]} rows={(jobs.data?.items ?? []).map((j) => [
          <span key="i" className="font-mono text-[10px]">{String(j.id)}</span>, String(j.type),
          <StatusPill key="s" tone={j.status === "succeeded" ? "good" : j.status === "failed" ? "critical" : "neutral"}>{String(j.status)}</StatusPill>,
          String(j.attempts), ago(Number(j.created_at)), j.duration_ms ? `${num(Number(j.duration_ms) / 1000, 1)} s` : "—", <span key="e" className="text-[11px] text-critical">{String(j.error ?? "")}</span>,
        ])} />)}</Panel> : null}
      {tab === "audit" ? <Panel title="Audit log" subtitle="IP addresses are stored as keyed hashes">{audit.isError ? adminError(audit.error) : audit.isLoading ? <Skeleton h={160} /> : (
        <Table dense head={["Time", "Principal", "Action", "Status", "Request"]} rows={(audit.data?.items ?? []).map((a) => [date(Number(a.ts), true), <span key="p" className="font-mono text-[10px]">{String(a.principal_id ?? a.principal_type)}</span>, String(a.action), String(a.status_code), <span key="r" className="font-mono text-[10px]">{String(a.request_id)}</span>])} />)}</Panel> : null}
      {tab === "errors" ? <Panel title="Grouped errors">{errors.isError ? adminError(errors.error) : errors.isLoading ? <Skeleton h={160} /> : (
        <Table dense head={["Type", "Location", "Count", "Last seen", "Message"]} rows={(errors.data?.items ?? []).map((e) => [String(e.type), <span key="l" className="font-mono text-[10px]">{String(e.location)}</span>, String(e.count), ago(Number(e.last_seen)), <span key="m" className="text-[11px]">{String(e.message).slice(0, 140)}</span>])} empty="No unresolved errors" />)}</Panel> : null}
      {tab === "usage" ? <Panel title="API usage (24 h)">{usage.isError ? adminError(usage.error) : usage.isLoading || !usage.data ? <Skeleton h={160} /> : (
        <Grid cols={2}>
          <Bars data={usage.data.routes.slice(0, 10).map((r) => ({ label: `${r.method} ${r.route.replace("/api/v1", "")}`.slice(0, 34), value: r.requests }))} format={(v) => num(v, 0)} />
          <Table dense head={["Route", "Requests", "p50", "p95"]} rows={usage.data.routes.slice(0, 15).map((r) => [<span key="r" className="font-mono text-[10px]">{r.method} {r.route}</span>, r.requests, `${num(r.p50_ms, 1)} ms`, `${num(r.p95_ms, 1)} ms`])} />
        </Grid>)}</Panel> : null}
      {tab === "users" ? <Panel title="Users and roles">{users.isError ? adminError(users.error) : users.isLoading ? <Skeleton h={160} /> : (
        <Table dense head={["Email", "Role", "Active", "Jobs", "Created"]} rows={(users.data?.items ?? []).map((u) => [u.email, u.role, u.is_active ? "yes" : "no", u.jobs, ago(u.created_at)])} />)}</Panel> : null}
    </div>
  );
}
