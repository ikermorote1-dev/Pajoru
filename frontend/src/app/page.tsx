"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { NAV } from "@/components/shell/nav";
import { EmptyState, ErrorState, Grid, PageHeader, Panel, Skeleton, Stat, StatusBadge, StatusPill, Table } from "@/components/ui";
import { api, type EpistemicStatus } from "@/lib/api";
import { num } from "@/lib/format";
import { useSeries } from "@/lib/hooks";

interface MethodsResp { statuses: Record<EpistemicStatus, string>; methods: Array<{ id: string; name: string; system: string; status: EpistemicStatus; causal: boolean }> }
interface Status { status: string; database: { dialect: string; timescaledb: boolean }; workers: unknown[]; jobs: Record<string, number>; version: string }

export default function Overview() {
  const series = useSeries();
  const methods = useQuery({ queryKey: ["methods"], queryFn: () => api.get<MethodsResp>("/methods"), staleTime: 3600_000 });
  const status = useQuery({ queryKey: ["control-status"], queryFn: () => api.get<Status>("/control/status"), refetchInterval: 30_000 });
  const board = useQuery({ queryKey: ["leaderboard"], queryFn: () => api.get<{ items: Array<{ id: string; title: string; score: number; kind: string }> }>("/network/leaderboard") });
  const items = series.data ?? [];
  const real = items.filter((s) => !s.synthetic);
  const synth = items.filter((s) => s.synthetic);
  const bars = items.reduce((a, s) => a + (s.rows ?? 0), 0);

  return (
    <div>
      <PageHeader system="Pajoru · Command" title="A research instrument for perpetual-futures markets"
        lede="Understand how markets behave, replay history without look-ahead, stress alternative scenarios and test hypotheses honestly. Every number carries its epistemic status, method, input-data hash and limitations." />

      <Grid cols={4} className="mb-6">
        <Stat label="Market series" value={series.isLoading ? "…" : items.length} hint={`${real.length} real · ${synth.length} synthetic`} status="observed" />
        <Stat label="Stored bars" value={series.isLoading ? "…" : num(bars, 0)} hint="UTC epoch-ms, SHA-256 snapshots" />
        <Stat label="Methods with cards" value={methods.data ? methods.data.methods.length : "…"} hint="assumptions + limitations exposed" />
        <Stat label="System" value={status.data ? status.data.status.toUpperCase() : "…"} tone={status.data?.status === "ok" ? "good" : status.data ? "warning" : undefined}
          hint={status.data ? `${status.data.database.dialect}${status.data.database.timescaledb ? " + TimescaleDB" : ""} · v${status.data.version}` : undefined} />
      </Grid>

      <Grid cols={3} className="mb-6">
        <Panel title="The epistemic contract" subtitle="Six statuses, rendered on every value" className="lg:col-span-1">
          {methods.isLoading ? <Skeleton h={200} /> : methods.isError ? <ErrorState error={methods.error} /> : (
            <ul className="space-y-2.5">
              {Object.entries(methods.data?.statuses ?? {}).map(([k, v]) => (
                <li key={k} className="flex items-start gap-3"><StatusBadge status={k as EpistemicStatus} /><span className="text-xs leading-relaxed text-ink-2">{v}</span></li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Data universe" subtitle="Provider, coverage and quality of each stored series" className="lg:col-span-2">
          {series.isLoading ? <Skeleton h={200} /> : series.isError ? <ErrorState error={series.error} /> : items.length === 0 ? (
            <EmptyState title="No data loaded" detail="Run `nexus demo` for the documented synthetic market, or `nexus demo --real` to download Binance USD-M archives (checksums verified)." />
          ) : (
            <Table dense head={["Symbol", "Provider", "Res.", "From", "To", "Rows", "Quality"]} rows={items.slice(0, 14).map((s) => [
              <span key="s" className="font-mono text-ink">{s.symbol}{s.synthetic ? <span className="ml-1.5 text-[10px] text-warning">SYN</span> : null}</span>,
              s.provider, s.resolution, s.first?.slice(0, 10) ?? "—", s.last?.slice(0, 10) ?? "—", num(s.rows, 0),
              s.quality_score === null ? "—" : <StatusPill key="q" tone={s.quality_score >= 95 ? "good" : s.quality_score >= 80 ? "warning" : "critical"}>{s.quality_score}</StatusPill>,
            ])} />
          )}
        </Panel>
      </Grid>

      <h2 className="mb-3 text-sm font-semibold tracking-wide text-ink-2">Twelve systems and the Bot Lab</h2>
      <div className="mb-6 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {NAV.flatMap((g) => g.items).sort((a, b) => a.code.localeCompare(b.code)).map((it) => (
          <Link key={it.href} href={it.href} className="group rounded-lg border border-line bg-surface/70 p-4 transition hover:border-accent/50 hover:bg-surface-2">
            <p className="font-mono text-[10px] tracking-[0.2em] text-accent">SYSTEM {it.code}</p>
            <p className="mt-1 text-sm font-semibold text-ink group-hover:text-accent-strong">{it.label}</p>
            <p className="mt-1 text-xs leading-relaxed text-ink-3">{it.blurb}</p>
          </Link>
        ))}
      </div>

      <Grid cols={2}>
        <Panel title="Research quality leaderboard" subtitle="Ranked by reproducibility, out-of-sample evidence, multiple-testing control and review — never by returns">
          {board.isLoading ? <Skeleton h={120} /> : board.isError ? <ErrorState error={board.error} /> : (board.data?.items.length ?? 0) === 0 ? (
            <EmptyState title="No publications yet" detail="Publish an experiment from the Quant Laboratory to start the ranking." />
          ) : (
            <Table dense head={["#", "Publication", "Kind", "Quality"]} rows={(board.data?.items ?? []).slice(0, 6).map((r, i) => [i + 1, <Link key="t" href="/network" className="text-ink hover:text-accent-strong">{r.title}</Link>, r.kind, <span key="s" className="num text-ink">{r.score}</span>])} />
          )}
        </Panel>
        <Panel title="Methods registry" subtitle="Causal methods can be used point-in-time; non-causal ones are flagged">
          {methods.data ? (
            <Table dense head={["Method", "System", "Status", "Causal"]} rows={methods.data.methods.slice(0, 10).map((m) => [
              <span key="n" className="text-ink">{m.name}</span>, <span key="s" className="font-mono text-xs">{m.system}</span>, <StatusBadge key="b" status={m.status} compact />,
              m.causal ? <StatusPill key="c" tone="good">yes</StatusPill> : <StatusPill key="c" tone="warning">full sample</StatusPill>,
            ])} />
          ) : <Skeleton h={160} />}
        </Panel>
      </Grid>
    </div>
  );
}
