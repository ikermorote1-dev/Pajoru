"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { LineChart, SERIES, type Point } from "@/components/charts";
import { MultiSeriesPicker, familyOf } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, StatusBadge, StatusPill, Table } from "@/components/ui";
import { api, type EpistemicStatus, type Result } from "@/lib/api";
import { date, num, pct, signedPct } from "@/lib/format";
import { useSeries } from "@/lib/hooks";

interface Ev { id: string; title: string; category: string; occurs_at: number; known_at: number; precision: string; scheduled: boolean; origin: string; source_name: string; source_url: string | null; verification: string; status: EpistemicStatus; assets: string[] }
interface StudyAsset { symbol: string; n_events: number; offsets: number[]; mean_car: number[]; car_ci_low: Array<number | null>; car_ci_high: Array<number | null>; mean_vol_ratio: number | null; t_p_value: number | null; placebo_p_value: number | null; mean_post_return: number; events: Array<{ event_ts: number; vol_ratio: number; post_return: number; post_max_drawdown: number }> }
interface Study { events: Array<{ id: string; title: string; occurs_at: number }>; assets: StudyAsset[]; windows: { pre: number; post: number; baseline: number } }

export default function EventIntelligence() {
  const series = useSeries();
  const [category, setCategory] = useState("monetary_policy");
  const [q, setQ] = useState("");
  const events = useQuery({ queryKey: ["events"], queryFn: () => api.get<{ items: Ev[]; categories: string[] }>("/events", { limit: 2000 }) });
  const items = useMemo(() => series.data ?? [], [series.data]);
  const hasReal = items.some((s) => !s.synthetic);
  const fam = useMemo(() => familyOf(items, !hasReal), [items, hasReal]);
  const [ids, setIds] = useState<number[]>([]);
  const picked = ids.length ? ids : fam.slice(0, 3).map((s) => s.id);
  const [post, setPost] = useState(24);
  const study = useMutation({
    mutationFn: () => api.post<Result<Study>>("/events/study", { series_ids: picked, category, pre: 24, post, baseline: 168, placebo_draws: 200 }),
  });
  const list = (events.data?.items ?? []).filter((e) => (!q || e.title.toLowerCase().includes(q.toLowerCase())));
  const categories = useMemo(() => Array.from(new Set((events.data?.items ?? []).map((e) => e.category))).sort(), [events.data]);
  const v = study.data?.value;
  return (
    <div>
      <PageHeader system="System 07 · Event Intelligence" title="What did markets do around documented events?"
        lede="A database of documented events — each with a named source, occurrence time, the time it became knowable and its verification status — plus event studies: abnormal returns and volatility against a pre-event baseline, with t-tests and a placebo test on random non-event dates." />
      <Notice>Seed events are curated from public primary sources and marked <strong>curated</strong>; Pajoru never generates real-world events. Statistically detected shocks are stored separately with their cause recorded as unknown.</Notice>

      <Grid cols={3} className="mt-4">
        <Panel title="Event database" subtitle={`${events.data?.items.length ?? 0} events`} className="lg:col-span-1 lg:self-start">
          <Input placeholder="Search titles" value={q} onChange={(e) => setQ(e.target.value)} className="mb-3 w-full" aria-label="Search events" />
          {events.isLoading ? <Skeleton h={300} /> : events.isError ? <ErrorState error={events.error} /> : (
            <ul className="max-h-[560px] space-y-1.5 overflow-y-auto pr-1">
              {[...list].reverse().map((e) => (
                <li key={e.id} className="rounded-md border border-line bg-surface-2/50 px-2.5 py-2">
                  <div className="flex items-start justify-between gap-2"><span className="text-xs font-medium text-ink">{e.title}</span><StatusBadge status={e.status} compact /></div>
                  <p className="mt-0.5 font-mono text-[10px] text-ink-3">{date(e.occurs_at, e.precision === "minute")} · {e.category}{e.scheduled ? " · scheduled" : ""}</p>
                  <p className="mt-0.5 text-[10px] text-ink-3">{e.source_url ? <a className="text-accent hover:underline" href={e.source_url} target="_blank" rel="noreferrer">{e.source_name}</a> : e.source_name} · {e.verification}</p>
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <div className="space-y-4 lg:col-span-2">
          <Panel title="Event study" subtitle="Cumulative abnormal return path (mean across events, 95 % t-interval) per asset">
            <div className="mb-3 flex flex-wrap items-end gap-3">
              <Field label="Category"><Select value={category} onChange={(e) => setCategory(e.target.value)}>{categories.map((c) => <option key={c} value={c}>{c}</option>)}</Select></Field>
              <Field label="Post-event bars"><Input type="number" min={2} max={500} value={post} onChange={(e) => setPost(Number(e.target.value))} className="w-24" /></Field>
              <Button variant="primary" onClick={() => study.mutate()} disabled={study.isPending || picked.length === 0}>{study.isPending ? "Running…" : "Run study"}</Button>
            </div>
            <div className="mb-3"><MultiSeriesPicker items={fam} value={picked} onChange={setIds} /></div>
            {study.isError ? <ErrorState error={study.error} /> : study.isPending ? <Skeleton h={260} /> : v ? (
              <>
                <LineChart xType="linear" xFormat={(x) => `${x > 0 ? "+" : ""}${x}`} zero yFormat={(x) => pct(x, 1)}
                  series={v.assets.map((a, i) => ({ id: a.symbol, label: a.symbol, points: a.offsets.map((o, k) => [o, a.mean_car[k]] as Point), color: SERIES[i % 8] }))}
                  bands={v.assets.length === 1 ? [{ id: "ci", label: "95 % CI", lo: v.assets[0].offsets.map((o, k) => [o, v.assets[0].car_ci_low[k] ?? NaN] as Point), hi: v.assets[0].offsets.map((o, k) => [o, v.assets[0].car_ci_high[k] ?? NaN] as Point) }] : []}
                  markers={[{ x: 0, label: "event bar" }]} />
                <Table dense head={["Asset", "Events", "Vol ratio", "t-test p", "Placebo p", "Mean post return"]} rows={v.assets.map((a) => [
                  <span key="s" className="font-mono text-ink">{a.symbol}</span>, a.n_events, a.mean_vol_ratio ? `${num(a.mean_vol_ratio, 2)}×` : "—",
                  a.t_p_value === null ? "—" : <StatusPill key="t" tone={a.t_p_value < 0.05 ? "warning" : "neutral"}>{num(a.t_p_value, 3)}</StatusPill>,
                  a.placebo_p_value === null ? "—" : <StatusPill key="p" tone={a.placebo_p_value < 0.05 ? "warning" : "neutral"}>{num(a.placebo_p_value, 3)}</StatusPill>,
                  signedPct(a.mean_post_return, 2),
                ])} />
                {study.data ? <Provenance result={study.data} /> : null}
              </>
            ) : <EmptyState title="Pick a category and assets, then run the study" detail="FOMC statements are scheduled at 14:00 New York time; the study aligns each event to the bar that contains it." />}
          </Panel>
          {v?.assets[0] ? (
            <Panel title={`Per-event detail — ${v.assets[0].symbol}`}>
              <Grid cols={4} className="mb-3">
                <Stat label="Events studied" value={v.assets[0].n_events} />
                <Stat label="Mean volatility ratio" status="estimated" value={v.assets[0].mean_vol_ratio ? `${num(v.assets[0].mean_vol_ratio, 2)}×` : "—"} hint="event window vs baseline" />
                <Stat label="Placebo p-value" status="estimated" value={num(v.assets[0].placebo_p_value, 3)} hint="random non-event dates" />
                <Stat label="Window" value={`−${v.windows.pre} / +${v.windows.post}`} hint={`baseline ${v.windows.baseline} bars`} />
              </Grid>
              <Table dense head={["Event bar (UTC)", "Vol ratio", "Post return", "Post max drawdown"]} rows={v.assets[0].events.map((e) => [date(e.event_ts, true), `${num(e.vol_ratio, 2)}×`, signedPct(e.post_return, 2), pct(e.post_max_drawdown, 2)])} />
            </Panel>
          ) : null}
        </div>
      </Grid>
    </div>
  );
}
