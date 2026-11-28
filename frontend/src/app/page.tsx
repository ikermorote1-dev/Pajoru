"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { EmptyState, ErrorState, Grid, PageHeader, Panel, Skeleton, Stat, StatusBadge, StatusPill, Table } from "@/components/ui";
import { api, type EpistemicStatus } from "@/lib/api";
import { num } from "@/lib/format";
import { useSeries } from "@/lib/hooks";

interface MethodsResp { statuses: Record<EpistemicStatus, string>; methods: Array<{ id: string; name: string; system: string; status: EpistemicStatus; causal: boolean }> }
interface Status { status: string; database: { dialect: string; timescaledb: boolean }; workers: unknown[]; jobs: Record<string, number>; version: string }

const START = [
  { href: "/mission", title: "Check today's risk", text: "Connect your MyFundedPerps account and see the chance of hitting your loss limit before midnight New York." },
  { href: "/pass-map", title: "See what it takes to pass", text: "The win rate and payoff your plan's rules require, and where your own trades put you." },
  { href: "/bot-lab", title: "Test a bot before running it", text: "Fees and swap included, judged on data the bot never saw." },
];

export default function Home() {
  const series = useSeries();
  const methods = useQuery({ queryKey: ["methods"], queryFn: () => api.get<MethodsResp>("/methods"), staleTime: 3600_000 });
  const status = useQuery({ queryKey: ["control-status"], queryFn: () => api.get<Status>("/control/status"), refetchInterval: 30_000 });
  const items = series.data ?? [];
  const real = items.filter((s) => !s.synthetic);
  const synth = items.filter((s) => s.synthetic);
  const bars = items.reduce((a, s) => a + (s.rows ?? 0), 0);

  return (
    <div>
      <PageHeader title="Pajoru" lede="Risk tools for MyFundedPerps traders, and a lab for testing ideas on real perpetual-futures data." />

      <div className="mb-6 grid grid-cols-1 gap-3 md:grid-cols-3">
        {START.map((s) => (
          <Link key={s.href} href={s.href} className="group rounded-[var(--radius-panel)] border border-line bg-surface p-4 transition hover:border-accent/60">
            <p className="text-sm font-semibold text-ink group-hover:text-accent-strong">{s.title} →</p>
            <p className="mt-1 text-sm text-ink-2">{s.text}</p>
          </Link>
        ))}
      </div>

      <Grid cols={3} className="mb-6">
        <Stat label="Markets loaded" value={series.isLoading ? "…" : items.length} hint={`${real.length} real, ${synth.length} synthetic`} />
        <Stat label="Price bars stored" value={series.isLoading ? "…" : num(bars, 0)} />
        <Stat label="Server" value={status.data ? (status.data.status === "ok" ? "OK" : status.data.status) : "…"} tone={status.data?.status === "ok" ? "good" : status.data ? "warning" : undefined}
          hint={status.data ? `${status.data.database.dialect}${status.data.database.timescaledb ? " with TimescaleDB" : ""}, version ${status.data.version}` : undefined} />
      </Grid>

      <Panel className="mb-6" title="Data loaded">
        {series.isLoading ? <Skeleton h={200} /> : series.isError ? <ErrorState error={series.error} /> : items.length === 0 ? (
          <EmptyState title="No data yet" detail="Run `nexus demo --real` to download Binance USD-M archives (checksums verified), or `nexus demo` for a synthetic market." />
        ) : (
          <Table dense head={["Market", "Source", "Bars", "From", "To", "Rows", "Quality"]} rows={items.slice(0, 14).map((s) => [
            <span key="s" className="font-mono text-ink">{s.symbol}{s.synthetic ? <span className="ml-1.5 text-[11px] text-warning">synthetic</span> : null}</span>,
            s.provider, s.resolution, s.first?.slice(0, 10) ?? "—", s.last?.slice(0, 10) ?? "—", num(s.rows, 0),
            s.quality_score === null ? "—" : <StatusPill key="q" tone={s.quality_score >= 95 ? "good" : s.quality_score >= 80 ? "warning" : "critical"}>{s.quality_score}</StatusPill>,
          ])} />
        )}
      </Panel>

      <Grid cols={2}>
        <Panel title="How numbers are labelled">
          {methods.isLoading ? <Skeleton h={160} /> : methods.isError ? <ErrorState error={methods.error} /> : (
            <ul className="space-y-2">
              {Object.entries(methods.data?.statuses ?? {}).map(([k, v]) => (
                <li key={k} className="grid grid-cols-[6.5rem_1fr] items-start gap-2 text-sm"><StatusBadge status={k as EpistemicStatus} /><span className="text-ink-2">{v}</span></li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Methods" subtitle="Methods that only use past data can be used in replay; the others are marked">
          {methods.data ? (
            <Table dense head={["Method", "Area", "Label", "Past data only"]} rows={methods.data.methods.slice(0, 10).map((m) => [
              <span key="n" className="text-ink">{m.name}</span>, <span key="s" className="text-xs">{m.system.replace(/_/g, " ")}</span>, <StatusBadge key="b" status={m.status} compact />,
              m.causal ? "yes" : <span key="c" className="text-warning">no</span>,
            ])} />
          ) : <Skeleton h={160} />}
        </Panel>
      </Grid>
    </div>
  );
}
