"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { LineChart, SERIES } from "@/components/charts";
import { MultiSeriesPicker, familyOf } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, StatusPill, Table } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { date, num, pct } from "@/lib/format";
import { saveBot } from "@/lib/handoff";
import { useSeries } from "@/lib/hooks";

interface Strategy { id: string; label: string; doc: string; params: Record<string, number[]> }
interface Summary { trades: number; mean_r: number | null; ci95: [number, number] | null; t_stat: number | null; win_rate: number | null; total_r: number }
interface Challenge { starts: number; pass: number; fail_daily: number; fail_drawdown: number; stalled: number; unresolved: number }
interface Lab {
  strategy: string; combinations: number; split_ts: number; chosen: Record<string, number>; train: Summary; test: Summary;
  test_gross_mean_r: number | null; deflated_sharpe_train: { dsr: number; n_trials: number } | null;
  verdict: { code: "edge_survived" | "inconclusive" | "no_edge" | "too_few_trades"; text: string };
  grid: Array<{ params: Record<string, number>; train: Summary; test: Summary }>;
  per_market_test: Record<string, Summary>; by_year: Record<string, Summary>; exit_reasons_test: Record<string, number>;
  cumulative_r: [number, number][]; challenge_test?: Challenge; markets: Array<{ symbol: string; resolution: string; bars: number }>;
  test_r: number[]; test_trades_per_day: number | null; test_avg_hold_hours: number | null;
}
interface Profile { id: string; name: string }

const DEFAULT_GRIDS: Record<string, Record<string, string>> = {
  ema_cross: { fast: "10, 20, 50", slow: "50, 100, 200" },
  breakout: { lookback: "10, 20, 55, 100" },
  rsi_reversion: { period: "14", lower: "20, 30", upper: "70, 80" },
};

const r = (v: number | null | undefined, d = 3) => (v === null || v === undefined ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)} R`);
const ci = (s: Summary) => (s.ci95 ? `95 % CI ${r(s.ci95[0], 2)} … ${r(s.ci95[1], 2)}` : "");

export default function BotLab() {
  const series = useSeries();
  const items = useMemo(() => series.data ?? [], [series.data]);
  const [family, setFamily] = useState<"real" | "synthetic">("real");
  const hasReal = items.some((s) => !s.synthetic);
  const fam = useMemo(() => familyOf(items, family === "synthetic" || !hasReal), [items, family, hasReal]);
  const [ids, setIds] = useState<number[]>([]);
  const picked = ids.length ? ids : fam.slice(0, 12).map((s) => s.id);
  const strategies = useQuery({ queryKey: ["botlab-strategies"], queryFn: async () => (await api.get<{ items: Strategy[] }>("/botlab/strategies")).items });
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: async () => (await api.get<{ items: Profile[] }>("/risk/profiles")).items });
  const [kind, setKind] = useState("ema_cross");
  const [grids, setGrids] = useState(DEFAULT_GRIDS);
  const [timeframe, setTimeframe] = useState("4h");
  const [stopAtr, setStopAtr] = useState(1.5);
  const [targetR, setTargetR] = useState(2);
  const [commission, setCommission] = useState(0.03);
  const [swap, setSwap] = useState(0.03);
  const [profile, setProfile] = useState("mfp-signature");
  const [size, setSize] = useState(100_000);
  const [riskPct, setRiskPct] = useState(0.25);
  const [reserve, setReserve] = useState(40);
  const strat = strategies.data?.find((s) => s.id === kind);

  const run = useMutation({
    mutationFn: () => {
      const grid: Record<string, number[]> = {};
      for (const [k, v] of Object.entries(grids[kind] ?? {})) grid[k] = v.split(/[,\s]+/).filter(Boolean).map(Number).filter((x) => Number.isFinite(x));
      return api.post<Result<Lab>>("/botlab/backtest", {
        series_ids: picked, timeframe, strategy: kind, grid,
        exits: { stop_atr: stopAtr, target_r: targetR },
        costs: { commission_per_fill: commission / 100, swap_per_day: swap / 100 },
        risk: { profile_id: profile, account_size: size, risk_pct: riskPct, reserve_frac: reserve / 100 },
      });
    },
  });
  const v = run.data?.value;
  const router = useRouter();
  const toPassMap = () => {
    if (!v) return;
    const ok = saveBot({
      label: `${strat?.label ?? v.strategy} (${Object.entries(v.chosen).map(([k, x]) => `${k} ${x}`).join(", ")})`,
      r: v.test_r, tradesPerDay: v.test_trades_per_day, holdHours: v.test_avg_hold_hours, profile, size, riskPct,
    });
    if (ok) router.push("/pass-map?from=bot-lab");
  };
  const tone = v?.verdict.code === "edge_survived" ? "good" : v?.verdict.code === "no_edge" ? "critical" : "warning";

  if (series.isLoading) return <Skeleton h={400} />;
  if (series.isError) return <ErrorState error={series.error} />;
  if (!fam.length) return <EmptyState title="No market data yet" detail="Load series with `nexus demo --real` or `nexus ingest` first." />;

  return (
    <div>
      <PageHeader system="System 08 · Bot Lab" title="Would this bot survive real costs?"
        lede="Test a rule-based trading bot on stored market data with MyFundedPerps costs (0.03 % per fill, hourly swap). Parameters are chosen on the first part of the history and judged only on the later part they never saw; the best version is then run through simulated evaluations with your rules and risk guard."
        actions={hasReal ? <Select aria-label="Data family" value={family} onChange={(e) => { setFamily(e.target.value as "real" | "synthetic"); setIds([]); }}><option value="real">Real market data</option><option value="synthetic">Synthetic universe</option></Select> : null} />

      <Panel className="mb-4" title="Bot" subtitle={strat?.doc}>
        <div className="mb-3"><p className="mb-1 text-[11px] font-medium tracking-wide text-ink-3 uppercase">Markets (up to 12)</p><MultiSeriesPicker items={fam} value={picked} onChange={setIds} max={12} /></div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Field label="Strategy"><Select value={kind} onChange={(e) => setKind(e.target.value)}>{(strategies.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}</Select></Field>
          {Object.entries(grids[kind] ?? {}).map(([k, val]) => (
            <Field key={k} label={k} hint="values to try, comma-separated"><Input value={val} onChange={(e) => setGrids({ ...grids, [kind]: { ...grids[kind], [k]: e.target.value } })} /></Field>
          ))}
          <Field label="Timeframe"><Select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>{["1h", "4h", "1d"].map((t) => <option key={t} value={t}>{t}</option>)}</Select></Field>
          <Field label="Stop (× ATR)"><Input type="number" min={0.2} max={20} step={0.1} value={stopAtr} onChange={(e) => setStopAtr(Number(e.target.value))} /></Field>
          <Field label="Target (× stop)"><Input type="number" min={0.2} max={20} step={0.1} value={targetR} onChange={(e) => setTargetR(Number(e.target.value))} /></Field>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-7">
          <Field label="Commission % / fill"><Input type="number" min={0} max={1} step={0.005} value={commission} onChange={(e) => setCommission(Number(e.target.value))} /></Field>
          <Field label="Swap % / day"><Input type="number" min={0} max={1} step={0.005} value={swap} onChange={(e) => setSwap(Number(e.target.value))} /></Field>
          <Field label="Evaluation rules"><Select value={profile} onChange={(e) => setProfile(e.target.value)}>{(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field label="Account size (USD)"><Input type="number" min={1000} step={1000} value={size} onChange={(e) => setSize(Number(e.target.value))} /></Field>
          <Field label="Risk % per trade"><Input type="number" min={0.05} max={5} step={0.05} value={riskPct} onChange={(e) => setRiskPct(Number(e.target.value))} /></Field>
          <Field label="Reserve % of daily limit"><Input type="number" min={0} max={90} step={5} value={reserve} onChange={(e) => setReserve(Number(e.target.value))} /></Field>
          <div className="flex items-end"><Button variant="primary" onClick={() => run.mutate()} disabled={run.isPending || picked.length === 0}>{run.isPending ? "Testing…" : "Test the bot"}</Button></div>
        </div>
      </Panel>

      {run.isError ? <ErrorState error={run.error} /> : null}
      {run.isPending ? <Skeleton h={360} /> : !v ? (
        <EmptyState title="Choose markets and a strategy, then test the bot" detail="Every parameter combination is tried on the training period; only the best one is judged on the test period. That is how a strategy that merely fits the past gets caught." />
      ) : (
        <>
          <div className="mb-4"><Notice tone={tone === "good" ? "info" : "warning"}>
            <StatusPill tone={tone}>{v.verdict.code.replace(/_/g, " ")}</StatusPill> <span className="ml-1">{v.verdict.text}</span>
          </Notice></div>
          {v.test_r.length >= 10 ? (
            <div className="mb-4 flex flex-wrap items-center gap-3 text-xs text-ink-2">
              <Button size="sm" onClick={toPassMap}>Put this bot on the Pass Map</Button>
              <span>See its {v.test_r.length} test-period trades against the odds of passing your evaluation.</span>
            </div>
          ) : null}
          <Grid cols={4} className="mb-4">
            <Stat label="Test period: result per trade" status="simulated" tone={tone} value={r(v.test.mean_r)} hint={`${ci(v.test)} · ${v.test.trades} trades`} />
            <Stat label="Training period" status="simulated" value={r(v.train.mean_r)} hint={`${ci(v.train)} · ${v.train.trades} trades`} />
            <Stat label="Test, before costs" status="simulated" value={r(v.test_gross_mean_r)} hint="what commission and swap take away" />
            <Stat label="Deflated Sharpe (training)" status="estimated" value={v.deflated_sharpe_train ? pct(v.deflated_sharpe_train.dsr, 0) : "—"} hint={`chosen from ${v.combinations} combinations: ${Object.entries(v.chosen).map(([k, x]) => `${k} ${x}`).join(", ")}`} />
          </Grid>
          <Grid cols={2} className="mb-4">
            <Panel title="Cumulative result (R) of the chosen version" subtitle={`Training before ${date(v.split_ts)}, test after (the bot never saw it while being chosen)`}>
              <LineChart yFormat={(x) => `${x.toFixed(0)} R`} zero markers={[{ x: v.split_ts, label: "test →" }]} series={[{ id: "cum", label: "Cumulative R", points: v.cumulative_r, color: SERIES[0] }]} />
              {run.data ? <Provenance result={run.data} /> : null}
            </Panel>
            <Panel title="Simulated evaluations on the test period" subtitle="One start every 30 days with your rules, risk per trade and reserve">
              {v.challenge_test ? (
                <Table dense head={["Outcome", "Starts", "Share"]} rows={([
                  ["Passed", v.challenge_test.pass], ["Failed: daily loss", v.challenge_test.fail_daily], ["Failed: drawdown", v.challenge_test.fail_drawdown],
                  ["Stalled behind the reserve", v.challenge_test.stalled], ["Unresolved", v.challenge_test.unresolved],
                ] as Array<[string, number]>).map(([label, n]) => [label, n, pct(v.challenge_test!.starts ? n / v.challenge_test!.starts : 0, 0)])} />
              ) : <p className="text-xs text-ink-3">No test trades to simulate.</p>}
              <p className="mt-2 text-[11px] text-st-simulated">Simulated from past trades; not a prediction of any future evaluation.</p>
            </Panel>
          </Grid>
          <Grid cols={2}>
            <Panel title="Every combination tried" subtitle="Chosen on training only; the test column shows what happened next">
              <Table dense head={["Parameters", "Train R/trade", "Test R/trade", "Test trades"]} rows={v.grid.map((g) => {
                const chosen = JSON.stringify(g.params) === JSON.stringify(v.chosen);
                return [<span key="p" className={chosen ? "font-semibold text-accent-strong" : ""}>{Object.entries(g.params).map(([k, x]) => `${k} ${x}`).join(", ")}{chosen ? " (chosen)" : ""}</span>, r(g.train.mean_r), r(g.test.mean_r), g.test.trades];
              })} />
            </Panel>
            <Panel title="By market (test period) and by year (whole history)">
              <Table dense head={["Market", "Trades", "Win rate", "R/trade"]} rows={Object.entries(v.per_market_test).map(([m, s]) => [m, s.trades, pct(s.win_rate, 0), r(s.mean_r)])} />
              <div className="mt-3"><Table dense head={["Year", "Trades", "R/trade", "Total R"]} rows={Object.entries(v.by_year).map(([y, s]) => [y, s.trades, r(s.mean_r), num(s.total_r, 1)])} /></div>
            </Panel>
          </Grid>
        </>
      )}
    </div>
  );
}
