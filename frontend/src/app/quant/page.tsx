"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { LineChart, SERIES, type Point } from "@/components/charts";
import { SeriesPicker } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Progress, Select, SignInPrompt, Skeleton, Stat, StatusBadge, StatusPill, Table, TextArea } from "@/components/ui";
import { api, type Job, waitForJob } from "@/lib/api";
import { ago, num, pct, shortHash } from "@/lib/format";
import { useAuth, defaultSeries, useSeries } from "@/lib/hooks";

interface Param { name: string; kind: string; default: number; low: number; high: number; description: string }
interface Signal { name: string; family: string; description: string; needs_funding: boolean; params: Param[] }
interface Fold { train_start: number; train_end: number; test_start: number; test_end: number; chosen: Record<string, number>; train_sharpe: number; test_sharpe: number }
interface ExpResult {
  signal: string; validation: string; grid_size: number; trials_counted: number; chosen_params: Record<string, number>;
  folds?: Fold[]; oos_metrics?: Record<string, number>; metrics?: Record<string, number>; is_sharpe_mean?: number; oos_sharpe_mean?: number;
  dsr: { dsr: number; psr_vs_zero: number; expected_max_sharpe_null: number }; pbo?: { pbo: number; prob_oos_loss: number } | null;
  equity: Point[]; sharpe_ci_annualised?: [number, number]; cost_sensitivity?: Array<{ multiplier: number; sharpe: number }>;
  leakage_audit: { passed: boolean; cut_points: number; max_deviation: number }; verdict: { label: string; notes: string[] };
}
interface Exp { id: string; name: string; version: number; status: string; created_at: number; result_hash: string | null; result?: ExpResult; summary?: { verdict?: { label: string } }; manifest?: { data?: Array<{ sha256: string }>; engine?: Record<string, string> } }

export default function QuantLab() {
  const qc = useQueryClient();
  const series = useSeries();
  const funding = useSeries("funding");
  const items = useMemo(() => series.data ?? [], [series.data]);
  const [chosen, setSid] = useState<number | undefined>(undefined);
  const sid = chosen ?? defaultSeries(items)?.id;
  const signals = useQuery({ queryKey: ["signals"], queryFn: async () => (await api.get<{ items: Signal[] }>("/quant/signals")).items });
  const [signal, setSignal] = useState("ma_crossover");
  const [gridText, setGridText] = useState('{"fast": [12, 24, 48], "slow": [96, 168, 336]}');
  const [method, setMethod] = useState("walk_forward");
  const [hypothesis, setHypothesis] = useState("Hourly trend following survives realistic costs out of sample.");
  const [commission, setCommission] = useState(0.00005);
  const [slippage, setSlippage] = useState(1);
  const [job, setJob] = useState<Job | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const spec = signals.data?.find((s) => s.name === signal);
  const current = items.find((s) => s.id === sid);
  const fundingFor = (funding.data ?? []).find((f) => f.symbol === current?.symbol && f.provider === current?.provider);

  const auth = useAuth();
  const list = useQuery({ queryKey: ["experiments"], queryFn: async () => (await api.get<{ items: Exp[] }>("/quant/experiments")).items, enabled: auth.signedIn });
  const run = useMutation({
    mutationFn: async () => {
      let grid: Record<string, number[]> = {};
      try { grid = gridText.trim() ? JSON.parse(gridText) : {}; } catch { throw new Error("Grid must be JSON, e.g. {\"lookback\": [24, 72, 168]}"); }
      const n = current?.rows ?? 0;
      const train = Math.max(300, Math.floor(n * 0.35));
      const test = Math.max(100, Math.floor(n * 0.12));
      const body = { spec: {
        name: `${current?.symbol} ${signal}`, hypothesis, series_id: sid, signal, grid, funding_series_id: spec?.needs_funding ? fundingFor?.id : undefined,
        costs: { commission_rate_per_fill: commission, slippage_bps: slippage, include_funding: true },
        validation: { method, train_bars: train, test_bars: test }, bootstrap: 200,
      } };
      const ref = await api.post<{ id: string; poll: string }>("/quant/experiments", body);
      await waitForJob(ref.poll.split("/").pop() as string, setJob);
      return ref.id;
    },
    onSuccess: (id) => { setSelected(id); setJob(null); qc.invalidateQueries({ queryKey: ["experiments"] }); },
  });
  const activeId = selected ?? list.data?.[0]?.id ?? null;
  const detail = useQuery({ queryKey: ["experiment", activeId], queryFn: () => api.get<Exp>(`/quant/experiments/${activeId}`), enabled: !!activeId && auth.signedIn });
  const rerun = useMutation({ mutationFn: () => api.post<{ status: string; original_hash: string; rerun_hash: string }>(`/quant/experiments/${activeId}/rerun`) });
  const r = detail.data?.result;
  const m = r?.oos_metrics ?? r?.metrics;

  return (
    <div>
      <PageHeader system="System 08 · Quant Laboratory" title="Test a hypothesis — and try hard to break it"
        lede="Causal signals with a leakage audit, next-bar execution with commissions, slippage and funding, walk-forward selection that never sees test data, and the statistics that punish data mining: Deflated Sharpe (counting every version you tried) and the Probability of Backtest Overfitting." />
      <Grid cols={3} className="mb-4">
        <Panel title="Experiment design" className="lg:col-span-2">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <Field label="Series"><SeriesPicker items={items} value={sid} onChange={setSid} /></Field>
            <Field label="Signal" hint={spec?.description}><Select value={signal} onChange={(e) => { setSignal(e.target.value); const s = signals.data?.find((x) => x.name === e.target.value); setGridText(s ? JSON.stringify(Object.fromEntries(s.params.slice(0, 2).map((p) => [p.name, [p.default, Math.min(p.high, p.kind === "int" ? Math.round(p.default * 2) : p.default * 1.5)]]))) : "{}"); }}>
              {(signals.data ?? []).map((s) => <option key={s.name} value={s.name}>{s.name} ({s.family})</option>)}
            </Select></Field>
            <Field label="Parameter grid (JSON)" hint={spec ? spec.params.map((p) => `${p.name} ∈ [${p.low}, ${p.high}]`).join(" · ") : undefined}><Input value={gridText} onChange={(e) => setGridText(e.target.value)} className="font-mono text-xs" /></Field>
            <Field label="Validation"><Select value={method} onChange={(e) => setMethod(e.target.value)}><option value="walk_forward">Walk-forward (recommended)</option><option value="holdout">Hold-out 30 %</option><option value="single">Single full-sample run</option></Select></Field>
            <Field label="Commission / fill" hint="MyFundedPerps publishes 0.005 % (0.00005)"><Input type="number" step={0.00001} min={0} value={commission} onChange={(e) => setCommission(Number(e.target.value))} /></Field>
            <Field label="Slippage (bps)"><Input type="number" step={0.5} min={0} value={slippage} onChange={(e) => setSlippage(Number(e.target.value))} /></Field>
            <div className="md:col-span-2"><Field label="Hypothesis (status: hypothesis)"><TextArea value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} className="min-h-16" /></Field></div>
          </div>
          {spec?.needs_funding && !fundingFor ? <div className="mt-3"><Notice tone="warning">This signal needs a funding-rate series for {current?.symbol}; ingest one first.</Notice></div> : null}
          <div className="mt-3 flex items-center gap-3">
            <Button variant="primary" onClick={() => run.mutate()} disabled={run.isPending || !sid || (auth.checked && !auth.canResearch)}>{run.isPending ? "Running experiment…" : "Run experiment"}</Button>
            {auth.checked && !auth.canResearch ? <span className="text-xs text-ink-3">Experiments are private to a researcher account. <a href="/login" className="text-accent hover:underline">Sign in →</a></span> : null}
            {job ? <div className="flex-1"><Progress value={job.progress} label={job.status} /></div> : null}
          </div>
          {run.isError ? <div className="mt-3"><ErrorState error={run.error} /></div> : null}
        </Panel>
        <Panel title="Your experiments">
          {auth.checked && !auth.signedIn ? <SignInPrompt what="your experiments" compact /> : list.isLoading ? <Skeleton h={160} /> : list.isError ? <ErrorState error={list.error} /> : (list.data ?? []).length === 0 ? <p className="text-xs text-ink-3">None yet.</p> : (
            <ul className="max-h-80 space-y-1.5 overflow-y-auto">
              {(list.data ?? []).map((e) => (
                <li key={e.id}><button type="button" onClick={() => setSelected(e.id)} className={`w-full rounded-md border px-2.5 py-1.5 text-left text-xs ${e.id === activeId ? "border-accent/50 bg-accent/5 text-ink" : "border-line text-ink-2 hover:text-ink"}`}>
                  <span className="line-clamp-1">{e.name} <span className="font-mono text-ink-3">v{e.version}</span></span>
                  <span className="mt-0.5 block font-mono text-[10px] text-ink-3">{e.status} · {ago(e.created_at)} · {e.summary?.verdict?.label ?? ""}</span>
                </button></li>
              ))}
            </ul>
          )}
        </Panel>
      </Grid>

      {detail.isLoading ? <Skeleton h={300} /> : !r ? <EmptyState title="Run or select an experiment" /> : (
        <>
          <Panel className="mb-4">
            <div className="flex flex-wrap items-center gap-3">
              <StatusBadge status="hypothesis" />
              <span className="text-sm font-semibold text-ink">{r.verdict.label}</span>
              {r.verdict.notes.map((n) => <span key={n} className="text-xs text-ink-3">· {n}</span>)}
              <span className="ml-auto flex items-center gap-2">
                {r.leakage_audit.passed ? <StatusPill tone="good">leakage audit passed ({r.leakage_audit.cut_points} cuts)</StatusPill> : <StatusPill tone="critical">leakage audit failed</StatusPill>}
                <Button size="sm" onClick={() => rerun.mutate()} disabled={rerun.isPending}>Verify reproducibility</Button>
                {rerun.data ? <StatusPill tone={rerun.data.status === "reproduced" ? "good" : "warning"}>{rerun.data.status}</StatusPill> : null}
              </span>
            </div>
          </Panel>
          <Grid cols={4} className="mb-4">
            <Stat label="Out-of-sample Sharpe" status="estimated" value={num(m?.sharpe, 2)} hint={r.sharpe_ci_annualised ? `bootstrap 95 % CI ${num(r.sharpe_ci_annualised[0], 2)} – ${num(r.sharpe_ci_annualised[1], 2)}` : undefined} />
            <Stat label="Deflated Sharpe probability" status="estimated" value={num(r.dsr.dsr, 2)} hint={`${r.trials_counted} trials counted · PSR vs 0: ${num(r.dsr.psr_vs_zero, 2)}`} tone={r.dsr.dsr >= 0.95 ? "good" : undefined} />
            <Stat label="Prob. of backtest overfitting" status="estimated" value={r.pbo ? num(r.pbo.pbo, 2) : "n/a"} hint={r.pbo ? `P(OOS loss of IS-best) ${pct(r.pbo.prob_oos_loss, 0)}` : "needs a parameter grid"} tone={r.pbo && r.pbo.pbo > 0.5 ? "critical" : undefined} />
            <Stat label="Max drawdown (OOS)" status="calculated" value={pct(m?.max_drawdown)} hint={`turnover ${num(m?.turnover_per_year, 0)}/yr · exposure ${pct(m?.exposure, 0)}`} />
          </Grid>
          <Grid cols={2}>
            <Panel title={method === "walk_forward" || r.folds ? "Out-of-sample equity (concatenated test windows)" : "Equity curve"} subtitle={`chosen params ${JSON.stringify(r.chosen_params)}`}>
              <LineChart yFormat={(v) => v.toFixed(2)} series={[{ id: "eq", label: "Equity (start = 1)", points: r.equity, color: SERIES[2] }]} />
              <p className="mt-2 font-mono text-[10px] text-ink-3">result {shortHash(detail.data?.result_hash, 16)} · data {shortHash(detail.data?.manifest?.data?.[0]?.sha256, 16)} · numpy {detail.data?.manifest?.engine?.numpy}</p>
            </Panel>
            {r.folds ? (
              <Panel title="Walk-forward folds" subtitle={`mean in-sample Sharpe ${num(r.is_sharpe_mean, 2)} → out-of-sample ${num(r.oos_sharpe_mean, 2)}`}>
                <Table dense head={["Test window", "Chosen", "IS Sharpe", "OOS Sharpe"]} rows={r.folds.map((f) => [
                  <span key="w" className="font-mono text-[11px]">{new Date(f.test_start).toISOString().slice(0, 10)} → {new Date(f.test_end).toISOString().slice(0, 10)}</span>,
                  <span key="c" className="font-mono text-[11px]">{Object.entries(f.chosen).map(([k, v]) => `${k}=${v}`).join(" ")}</span>,
                  num(f.train_sharpe, 2), <span key="o" className={f.test_sharpe < 0 ? "text-[#eb6263]" : "text-ink"}>{num(f.test_sharpe, 2)}</span>,
                ])} />
              </Panel>
            ) : r.cost_sensitivity ? (
              <Panel title="Cost sensitivity" subtitle="Sharpe as commissions and slippage are scaled">
                <LineChart xType="linear" xFormat={(x) => `${x}×`} yFormat={(v) => v.toFixed(2)} zero series={[{ id: "s", label: "Sharpe", points: r.cost_sensitivity.map((c) => [c.multiplier, c.sharpe] as Point), color: SERIES[1] }]} />
              </Panel>
            ) : null}
          </Grid>
        </>
      )}
    </div>
  );
}
