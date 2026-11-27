"use client";

import { useMutation } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Histogram, LineChart, SERIES, Tornado, type Point } from "@/components/charts";
import { SeriesPicker } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, Table } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { num, pct, price, signedPct } from "@/lib/format";
import { defaultSeries, useSeries } from "@/lib/hooks";

interface Scenario {
  name: string; model: string; horizon: number; n_paths: number; seed: number; resolution: string;
  baseline: { symbol: string; last_close: number; start: number; end: number; synthetic: boolean };
  calibration: { sigma_annualised: number };
  fan: { steps: number[]; p5: number[]; p25: number[]; p50: number[]; p75: number[]; p95: number[] };
  terminal: { median_return: number; mean_return: number; mean_return_mc_se: number; p05: number; p95: number; var_95: number; es_95: number; histogram: { edges: number[]; counts: number[] } };
  max_drawdown: { median: number; p95: number };
  loss_probabilities: Array<{ threshold: number; probability: number; mc_se: number }>;
  drawdown_probabilities: Array<{ threshold: number; probability: number; mc_se: number }>;
  analytic_check: { log_sd: number; simulated_log_sd: number } | null;
  disclaimer: string;
}
interface Sens { metric: string; baseline_value: number; bars: Array<{ parameter: string; low_value: number; high_value: number; metric_at_low: number; metric_at_high: number }> }

const MODELS = [
  { id: "bootstrap", label: "Stationary block bootstrap", hint: "history repeats in blocks" },
  { id: "garch_fhs", label: "GARCH filtered historical simulation", hint: "volatility clusters" },
  { id: "jump_diffusion", label: "Merton jump-diffusion", hint: "Poisson jumps" },
  { id: "gbm", label: "Geometric Brownian motion", hint: "i.i.d. Gaussian benchmark" },
];

export default function Butterfly() {
  const series = useSeries();
  const items = useMemo(() => series.data ?? [], [series.data]);
  const [chosen, setSid] = useState<number | undefined>(undefined);
  const sid = chosen ?? defaultSeries(items)?.id;
  const [model, setModel] = useState("bootstrap");
  const [horizonDays, setHorizonDays] = useState(30);
  const [paths, setPaths] = useState(2000);
  const [seed, setSeed] = useState(7);
  const [volMult, setVolMult] = useState(1);
  const [shock, setShock] = useState(0);
  const [shockDay, setShockDay] = useState(1);
  const current = items.find((s) => s.id === sid);
  const barsPerDay = current?.resolution === "1d" ? 1 : current?.resolution === "4h" ? 6 : 24;
  const baselineStart = current?.last_ts ? new Date(current.last_ts - 365 * 86_400_000).toISOString() : undefined;
  const spec = () => ({
    name: shock ? `${current?.symbol} with ${pct(shock, 0)} shock` : `${current?.symbol} baseline`,
    series_id: sid, baseline_start: baselineStart, model, horizon: horizonDays * barsPerDay, n_paths: paths, seed, vol_multiplier: volMult,
    shocks: shock ? [{ at_step: Math.min(horizonDays * barsPerDay - 1, shockDay * barsPerDay), log_return: Math.log(1 + shock) }] : [],
  });
  const run = useMutation({ mutationFn: () => api.post<Result<Scenario>>("/butterfly/scenario", spec()) });
  const sens = useMutation({ mutationFn: () => api.post<Result<Sens>>("/butterfly/sensitivity", { base: { ...spec(), n_paths: Math.min(paths, 1500) }, metric: "p_loss_10" }) });
  const save = useMutation({ mutationFn: () => api.post<{ id: string; result_hash: string }>("/butterfly/simulations", spec()) });

  const v = run.data?.value;
  const fan = useMemo(() => {
    if (!v) return null;
    const t0 = v.baseline.end;
    const step = v.resolution === "1d" ? 86_400_000 : v.resolution === "4h" ? 4 * 3_600_000 : 3_600_000;
    const at = (k: number) => t0 + (k + 1) * step;
    const mk = (arr: number[]): Point[] => v.fan.steps.map((s, i) => [at(s), arr[i]]);
    return { p5: mk(v.fan.p5), p25: mk(v.fan.p25), p50: mk(v.fan.p50), p75: mk(v.fan.p75), p95: mk(v.fan.p95) };
  }, [v]);

  if (series.isLoading) return <Skeleton h={400} />;
  if (!items.length) return <EmptyState title="No data to calibrate on" />;

  return (
    <div>
      <PageHeader system="System 04 · Butterfly Engine" title="What could have happened instead?"
        lede="A controlled laboratory for alternative scenarios: calibrate a model on the last year, perturb volatility or inject a shock, and simulate thousands of paths with a fixed seed. Every output is a conditional, simulated statement — never a forecast." />
      <Notice tone="simulated">Simulated scenarios did not happen and are not predictions. Monte Carlo standard errors are reported for every probability; calibration uncertainty is not propagated.</Notice>

      <Panel className="my-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
          <div className="col-span-2"><Field label="Baseline series"><SeriesPicker items={items} value={sid} onChange={setSid} /></Field></div>
          <div className="col-span-2"><Field label="Model" hint={MODELS.find((m) => m.id === model)?.hint}><Select value={model} onChange={(e) => setModel(e.target.value)}>{MODELS.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}</Select></Field></div>
          <Field label="Horizon (days)"><Input type="number" min={1} max={365} value={horizonDays} onChange={(e) => setHorizonDays(Number(e.target.value))} /></Field>
          <Field label="Paths"><Input type="number" min={100} max={20000} step={100} value={paths} onChange={(e) => setPaths(Number(e.target.value))} /></Field>
          <Field label="Seed"><Input type="number" min={0} value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
          <Field label="Volatility ×"><Input type="number" min={0.1} max={5} step={0.1} value={volMult} onChange={(e) => setVolMult(Number(e.target.value))} /></Field>
          <Field label="Shock size" hint="e.g. -0.2 = −20 %"><Input type="number" min={-0.9} max={2} step={0.05} value={shock} onChange={(e) => setShock(Number(e.target.value))} /></Field>
          <Field label="Shock on day"><Input type="number" min={0} max={horizonDays} value={shockDay} onChange={(e) => setShockDay(Number(e.target.value))} /></Field>
          <div className="col-span-2 flex items-end gap-2">
            <Button variant="primary" onClick={() => run.mutate()} disabled={!sid || run.isPending}>{run.isPending ? "Simulating…" : "Run scenario"}</Button>
            <Button onClick={() => sens.mutate()} disabled={!sid || sens.isPending}>{sens.isPending ? "Running…" : "Sensitivity"}</Button>
          </div>
        </div>
      </Panel>

      {run.isError ? <ErrorState error={run.error} /> : null}
      {run.isPending ? <Skeleton h={400} /> : v && fan ? (
        <>
          <Grid cols={4} className="mb-4">
            <Stat label="Median terminal return" status="simulated" value={signedPct(v.terminal.median_return)} hint={`mean ${signedPct(v.terminal.mean_return)} ± ${pct(v.terminal.mean_return_mc_se, 2)} (MC s.e.)`} />
            <Stat label="95 % VaR / ES (horizon)" status="simulated" value={`${pct(v.terminal.var_95)} / ${pct(v.terminal.es_95)}`} />
            <Stat label="Median max drawdown" status="simulated" value={pct(v.max_drawdown.median)} hint={`95th percentile ${pct(v.max_drawdown.p95)}`} />
            <Stat label="Calibrated volatility" status="estimated" value={pct(v.calibration.sigma_annualised)} hint={`${v.n_paths} paths · seed ${v.seed}`} />
          </Grid>
          <Grid cols={3}>
            <Panel title={`Fan chart — ${v.baseline.symbol} price paths`} subtitle="5–95 % and 25–75 % bands, median line (simulated)" className="lg:col-span-2">
              <LineChart yFormat={(x) => price(x)} series={[{ id: "p50", label: "Median", points: fan.p50, color: SERIES[4] }]}
                bands={[{ id: "b90", label: "5–95 %", lo: fan.p5, hi: fan.p95, color: SERIES[4], opacity: 0.12 }, { id: "b50", label: "25–75 %", lo: fan.p25, hi: fan.p75, color: SERIES[4], opacity: 0.22 }]} />
              {run.data ? <Provenance result={run.data} /> : null}
            </Panel>
            <Panel title="Terminal return distribution" subtitle="Vertical lines: 5th percentile and median">
              <Histogram edges={v.terminal.histogram.edges} counts={v.terminal.histogram.counts} color={SERIES[4]} markers={[{ x: v.terminal.p05, label: "p5" }, { x: v.terminal.median_return, label: "median" }]} />
              <Table dense head={["Loss ≥", "P (simulated)", "MC s.e."]} rows={v.loss_probabilities.map((l) => [pct(l.threshold, 0), pct(l.probability, 1), pct(l.mc_se, 2)])} />
              {v.analytic_check ? <p className="mt-2 text-[11px] text-ink-3">GBM check: simulated log s.d. {num(v.analytic_check.simulated_log_sd, 4)} vs analytic {num(v.analytic_check.log_sd, 4)}</p> : null}
              <div className="mt-3 flex items-center gap-2">
                <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending}>Save as reproducible simulation</Button>
                {save.data ? <a className="text-xs text-accent hover:underline" href={`/api/v1/butterfly/simulations/${save.data.id}/report.md`} target="_blank" rel="noreferrer">Markdown report ↗</a> : null}
              </div>
              {save.isError ? <ErrorState error={save.error} /> : null}
            </Panel>
          </Grid>
        </>
      ) : !run.isError ? <EmptyState title="Configure a scenario and run it" detail="Try a −20 % shock on day 1 with the GARCH model and compare it with the bootstrap baseline." /> : null}

      {sens.isError ? <div className="mt-4"><ErrorState error={sens.error} /></div> : null}
      {sens.data ? (
        <Panel title="Sensitivity: P(loss ≥ 10 %) under one-at-a-time perturbations" subtitle="Common random numbers (same seed) for every run; interactions are not captured" className="mt-4">
          <Tornado baseline={sens.data.value.baseline_value} format={(x) => pct(x, 1)} bars={sens.data.value.bars.map((b) => ({
            label: b.parameter, low: b.metric_at_low, high: b.metric_at_high, lowLabel: String(b.low_value), highLabel: String(b.high_value),
          }))} />
          <Provenance result={sens.data} />
        </Panel>
      ) : null}
    </div>
  );
}
