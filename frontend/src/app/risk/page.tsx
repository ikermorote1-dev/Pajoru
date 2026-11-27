"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Histogram, LineChart, SERIES } from "@/components/charts";
import { SeriesPicker } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, StatusPill, Table, Tabs, TextArea } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { date, num, pct, usd } from "@/lib/format";
import { defaultSeries, useSeries } from "@/lib/hooks";

interface Profile { id: string; name: string; firm: string | null; verified: boolean; params: Record<string, number | string | null | boolean>; source: { sources?: string[]; retrieved_at?: string; notes?: string; assumptions?: string[]; account_sizes_usd?: number[] } }
interface Level { risk_per_trade: number; p_pass: number; p_pass_ci: [number, number]; p_fail_daily: number; p_fail_drawdown: number; p_unresolved: number; median_days_to_pass: number | null; mean_fees: number; expected_r_per_trade: number }
interface Challenge { levels: Level[]; best_risk_per_trade: number; best_p_pass: number; disclaimer: string }
interface Tail { tail: { historical_var: number; historical_es: number; gaussian_var: number; cornish_fisher_var: number; excess_kurtosis: number; hist_var_ci: [number, number] }; worst_windows: Array<{ start: number; end: number; return: number }>; histogram: { edges: number[]; counts: number[] }; annualised_vol: number }
interface EquityReport {
  compliance: { status: string; breaches: Array<{ rule: string; ts: number; message: string }>; distance: Record<string, number | null>; progress_to_target: number | null; trading_days: number };
  health: { score: number; explanation: string };
  drawdown: { max_drawdown: number; current_drawdown: number };
  series: { equity: [number, number][]; max_drawdown_floor: [number, number][]; daily_loss_floor: [number, number][] };
}

export default function RiskIntelligence() {
  const [tab, setTab] = useState<"simulator" | "compliance" | "market">("simulator");
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: async () => (await api.get<{ items: Profile[] }>("/risk/profiles")).items });
  const [pid, setPid] = useState("mfp-signature-reported");
  const [size, setSize] = useState(50_000);
  const profile = profiles.data?.find((p) => p.id === pid);
  return (
    <div>
      <PageHeader system="System 06 · Risk Intelligence" title="Will this account survive its rules?"
        lede="Prop-firm rule engine, evaluation simulator and tail-risk analytics. MyFundedPerps tiers are included as rule profiles built from public third-party listings — marked unverified, with their sources and assumptions shown." />
      <Panel className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Rule profile">
            <Select value={pid} onChange={(e) => setPid(e.target.value)} className="min-w-72">
              {(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}{p.verified ? "" : " — unverified"}</option>)}
            </Select>
          </Field>
          <Field label="Account size (USD)"><Input type="number" min={1000} step={1000} value={size} onChange={(e) => setSize(Number(e.target.value))} className="w-36" /></Field>
          {profile ? (
            <div className="flex flex-wrap gap-2 text-xs">
              <StatusPill tone="neutral">target {pct(Number(profile.params.profit_target_pct), 0)}</StatusPill>
              <StatusPill tone="neutral">{String(profile.params.drawdown_type)} drawdown {pct(Number(profile.params.max_drawdown_pct), 0)}</StatusPill>
              <StatusPill tone="neutral">daily loss {profile.params.daily_loss_pct ? pct(Number(profile.params.daily_loss_pct), 0) : "none"}</StatusPill>
              <StatusPill tone="neutral">commission {pct(Number(profile.params.commission_rate_per_fill), 3)} / fill</StatusPill>
              {profile.verified ? <StatusPill tone="good">verified template</StatusPill> : <StatusPill tone="warning">unverified — confirm with the firm</StatusPill>}
            </div>
          ) : null}
        </div>
        {profile && !profile.verified ? (
          <div className="mt-3"><Notice tone="warning">
            <strong>Sources:</strong> {profile.source.sources?.join(" · ")} (retrieved {profile.source.retrieved_at}). {profile.source.notes}
            {profile.source.assumptions?.length ? <> <strong>Assumptions:</strong> {profile.source.assumptions.join(" ")}</> : null}
          </Notice></div>
        ) : null}
      </Panel>
      <div className="mb-4"><Tabs value={tab} onChange={setTab} tabs={[{ id: "simulator", label: "Evaluation simulator" }, { id: "compliance", label: "Rule compliance" }, { id: "market", label: "Market tail risk" }]} /></div>
      {tab === "simulator" ? <Simulator pid={pid} size={size} /> : null}
      {tab === "compliance" ? <Compliance pid={pid} size={size} /> : null}
      {tab === "market" ? <MarketTail /> : null}
    </div>
  );
}

function Simulator({ pid, size }: { pid: string; size: number }) {
  const [winRate, setWinRate] = useState(0.45);
  const [rr, setRr] = useState(1.8);
  const [tpd, setTpd] = useState(3);
  const [stop, setStop] = useState(0.01);
  const [days, setDays] = useState(60);
  const run = useMutation({
    mutationFn: () => api.post<Result<Challenge>>("/risk/prop-challenge", {
      profile_id: pid, account_size: size, n_paths: 4000, max_days: days, seed: 1,
      model: { kind: "parametric", win_rate: winRate, reward_risk: rr, trades_per_day: tpd, stop_distance_pct: stop },
      risk_grid: [0.0025, 0.005, 0.0075, 0.01, 0.0125, 0.015, 0.02, 0.025, 0.03],
    }),
  });
  const expectancy = winRate * rr - (1 - winRate);
  const v = run.data?.value;
  const curve = (key: "p_pass" | "p_fail_daily" | "p_fail_drawdown") => (v?.levels ?? []).map((l) => [l.risk_per_trade, l[key]] as [number, number]);
  return (
    <>
      <Panel className="mb-4" title="Assumed trade model" subtitle="The edge is an input, not a finding: the simulator answers 'if my trades look like this, how does sizing change my odds?'">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
          <Field label="Win rate"><Input type="number" min={0.05} max={0.95} step={0.01} value={winRate} onChange={(e) => setWinRate(Number(e.target.value))} /></Field>
          <Field label="Reward : risk"><Input type="number" min={0.2} max={10} step={0.1} value={rr} onChange={(e) => setRr(Number(e.target.value))} /></Field>
          <Field label="Trades / day"><Input type="number" min={0.2} max={50} step={0.5} value={tpd} onChange={(e) => setTpd(Number(e.target.value))} /></Field>
          <Field label="Stop distance"><Input type="number" min={0.001} max={0.2} step={0.001} value={stop} onChange={(e) => setStop(Number(e.target.value))} /></Field>
          <Field label="Max days"><Input type="number" min={5} max={365} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
          <div className="flex items-end"><Button variant="primary" onClick={() => run.mutate()} disabled={run.isPending}>{run.isPending ? "Simulating 36k paths…" : "Simulate evaluation"}</Button></div>
        </div>
        <p className="mt-2 text-xs text-ink-3">Assumed expectancy <span className="num text-ink">{expectancy.toFixed(2)} R</span> per trade before commissions{expectancy <= 0 ? " — negative edge: passing is luck" : ""}.</p>
      </Panel>
      {run.isError ? <ErrorState error={run.error} /> : null}
      {run.isPending ? <Skeleton h={320} /> : v ? (
        <>
          <Grid cols={4} className="mb-4">
            <Stat label="Best P(pass)" status="simulated" value={pct(v.best_p_pass)} hint={`at ${pct(v.best_risk_per_trade, 2)} risk per trade`} />
            <Stat label="Wilson 95 % interval" status="simulated" value={`${pct(run.data?.uncertainty?.low ?? null)} – ${pct(run.data?.uncertainty?.high ?? null)}`} />
            <Stat label="Fail by daily loss (best level)" status="simulated" value={pct(v.levels.find((l) => l.risk_per_trade === v.best_risk_per_trade)?.p_fail_daily)} />
            <Stat label="Fail by drawdown (best level)" status="simulated" value={pct(v.levels.find((l) => l.risk_per_trade === v.best_risk_per_trade)?.p_fail_drawdown)} />
          </Grid>
          <Grid cols={2}>
            <Panel title="Outcome probabilities by risk per trade" subtitle="Simulated; each level uses the same random numbers">
              <LineChart xType="linear" xFormat={(x) => pct(x, 2)} yDomain={[0, 1]} yFormat={(x) => pct(x, 0)} series={[
                { id: "pass", label: "Pass", points: curve("p_pass"), color: SERIES[2] },
                { id: "daily", label: "Fail: daily loss", points: curve("p_fail_daily"), color: SERIES[1] },
                { id: "dd", label: "Fail: max drawdown", points: curve("p_fail_drawdown"), color: SERIES[7] },
              ]} />
              {run.data ? <Provenance result={run.data} /> : null}
            </Panel>
            <Panel title="Level detail">
              <Table dense head={["Risk / trade", "P(pass)", "95 % CI", "Daily", "Drawdown", "Unresolved", "Median days", "Fees"]} rows={v.levels.map((l) => [
                pct(l.risk_per_trade, 2), <span key="p" className="num text-ink">{pct(l.p_pass)}</span>, `${pct(l.p_pass_ci[0])}–${pct(l.p_pass_ci[1])}`,
                pct(l.p_fail_daily), pct(l.p_fail_drawdown), pct(l.p_unresolved), l.median_days_to_pass ?? "—", usd(l.mean_fees),
              ])} />
              <p className="mt-2 text-[11px] text-st-simulated">{v.disclaimer}</p>
            </Panel>
          </Grid>
        </>
      ) : <EmptyState title="Set your assumed trade statistics and simulate" detail="Higher risk per trade reaches the target faster but hits the daily-loss and drawdown floors more often. The curve shows where that trade-off peaks under your assumptions." />}
    </>
  );
}

function Compliance({ pid, size }: { pid: string; size: number }) {
  const [text, setText] = useState("");
  const sample = useMemo(() => {
    const t0 = Date.UTC(2026, 9, 1);
    let eq = size;
    const lines: string[] = [];
    for (let i = 0; i < 24 * 20; i += 6) {
      eq += Math.round((Math.sin(i / 17) * 0.004 + Math.cos(i / 7) * 0.003) * size);
      lines.push(`${new Date(t0 + i * 3_600_000).toISOString()},${eq}`);
    }
    return lines.join("\n");
  }, [size]);
  const run = useMutation({
    mutationFn: (raw: string) => {
      const equity = raw.trim().split(/\n+/).map((l) => l.split(/[,;\t]/)).filter((p) => p.length >= 2).map((p) => [p[0].trim(), Number(p[1])] as [string, number]);
      return api.post<Result<EquityReport>>("/risk/analyze-equity", { equity, profile_id: pid, account_size: size });
    },
  });
  const v = run.data?.value;
  const c = v?.compliance;
  return (
    <Grid cols={3}>
      <Panel title="Equity history" subtitle="One 'timestamp,equity' pair per line (ISO-8601 with Z, or epoch). Hyperliquid accounts can be synced read-only via the API.">
        <TextArea value={text} onChange={(e) => setText(e.target.value)} placeholder="2026-10-01T00:00:00Z,50000" className="h-56 w-full font-mono text-xs" />
        <div className="mt-2 flex gap-2">
          <Button variant="primary" onClick={() => run.mutate(text || sample)} disabled={run.isPending}>Evaluate</Button>
          <Button variant="ghost" onClick={() => setText(sample)}>Load example</Button>
        </div>
        {run.isError ? <div className="mt-2"><ErrorState error={run.error} /></div> : null}
      </Panel>
      <div className="space-y-4 lg:col-span-2">
        {!v || !c ? <EmptyState title="Paste an equity history to evaluate it against the selected rules" /> : (
          <>
            <Grid cols={4}>
              <Stat label="Status" value={<StatusPill tone={c.status === "failed" ? "critical" : c.status === "passed" ? "good" : "neutral"}>{c.status}</StatusPill>} hint={`${c.trading_days} trading days`} />
              <Stat label="Room to drawdown floor" status="calculated" value={usd(c.distance.to_max_drawdown_floor)} tone={(c.distance.to_max_drawdown_floor ?? 0) < size * 0.01 ? "critical" : undefined} />
              <Stat label="Room to daily-loss floor" status="calculated" value={c.distance.to_daily_loss_floor === null ? "n/a" : usd(c.distance.to_daily_loss_floor)} />
              <Stat label="Health score" status="calculated" value={num(v.health.score, 0)} hint={v.health.explanation} />
            </Grid>
            <Panel title="Equity against the rule floors" subtitle="Static/trailing drawdown floor and start-of-day daily-loss floor">
              <LineChart yFormat={(x) => usd(x)} series={[
                { id: "eq", label: "Equity", points: v.series.equity, color: SERIES[0] },
                { id: "dd", label: "Max-drawdown floor", points: v.series.max_drawdown_floor, color: SERIES[7], dashed: true },
                { id: "dl", label: "Daily-loss floor", points: v.series.daily_loss_floor.filter((p) => Number.isFinite(p[1])), color: SERIES[1], dashed: true },
              ]} />
              {c.breaches.length ? <ul className="mt-2 space-y-1 text-xs text-critical">{c.breaches.map((b) => <li key={b.ts}>✕ {date(b.ts, true)} — {b.rule}: {b.message}</li>)}</ul> : <p className="mt-2 text-xs text-good">✓ No rule breached in this history.</p>}
              {run.data ? <Provenance result={run.data} /> : null}
            </Panel>
          </>
        )}
      </div>
    </Grid>
  );
}

function MarketTail() {
  const series = useSeries();
  const items = useMemo(() => series.data ?? [], [series.data]);
  const [chosen, setSid] = useState<number | undefined>(undefined);
  const sid = chosen ?? defaultSeries(items)?.id;
  const tail = useQuery({ queryKey: ["tail", sid], queryFn: () => api.get<Result<Tail>>(`/risk/series/${sid}/tail`, { level: 0.99, window: 24 }), enabled: sid !== undefined });
  const t = tail.data?.value;
  return (
    <>
      <div className="mb-4"><SeriesPicker items={items} value={sid} onChange={setSid} /></div>
      {tail.isLoading ? <Skeleton h={300} /> : tail.isError ? <ErrorState error={tail.error} /> : t ? (
        <>
          <Grid cols={4} className="mb-4">
            <Stat label="99 % one-bar VaR (historical)" status="estimated" value={pct(t.tail.historical_var, 2)} hint={`95 % CI ${pct(t.tail.hist_var_ci[0], 2)}–${pct(t.tail.hist_var_ci[1], 2)}`} />
            <Stat label="Expected shortfall 99 %" status="estimated" value={pct(t.tail.historical_es, 2)} />
            <Stat label="Gaussian vs Cornish–Fisher VaR" status="estimated" value={`${pct(t.tail.gaussian_var, 2)} / ${pct(t.tail.cornish_fisher_var, 2)}`} hint={`excess kurtosis ${num(t.tail.excess_kurtosis, 1)}`} />
            <Stat label="Annualised volatility" status="calculated" value={pct(t.annualised_vol)} />
          </Grid>
          <Grid cols={2}>
            <Panel title="Distribution of one-bar log returns" subtitle="Clipped at the 0.1 % / 99.9 % quantiles for display">
              <Histogram edges={t.histogram.edges} counts={t.histogram.counts} markers={[{ x: -t.tail.historical_var, label: "VaR 99 %", color: "#eb6263" }]} />
              {tail.data ? <Provenance result={tail.data} /> : null}
            </Panel>
            <Panel title="Worst 24-bar windows (observed)">
              <Table dense head={["From", "To", "Return"]} rows={t.worst_windows.map((w) => [date(w.start, true), date(w.end, true), <span key="r" className="num text-[#eb6263]">{pct(w.return, 2)}</span>])} />
            </Panel>
          </Grid>
        </>
      ) : null}
    </>
  );
}
