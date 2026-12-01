"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Histogram, LineChart, SERIES } from "@/components/charts";
import { SeriesPicker } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, StatusBadge, StatusPill, Table, Tabs, TextArea } from "@/components/ui";
import { useMfpConnection } from "@/lib/mfp";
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

type Rules = Record<string, number | string | null | boolean>;
interface LiveRules { label: string; params: Rules; size: number }
interface Limit { limit: number | null; floor: number | null; room: number | null; used_share: number | null }
interface MfpAccount {
  id: string; account_number: string; name: string; stage: string; status: string; starting_balance: number; balance: number;
  equity: number | null; unrealized_pnl: number | null; marks_complete: boolean; observed_at: number;
  daily_loss: Limit; max_drawdown: Limit; profit: { target: number | null; remaining: number | null }; rules: Rules;
  policy: { manual_trading_blocked: boolean; opening_exposure_restricted: boolean; payout_pending: boolean; max_open_positions: number; trades_per_minute: number; min_order_notional_usd: number };
  open_positions: Array<{ symbol: string; side: string; size: number; entry_price: number; leverage: number; realized_pnl: number; fees: number; funding: number }>;
}
interface MfpSnapshot { status: "observed"; environment: "sandbox" | "live"; accounts: MfpAccount[]; retrieved_at: number; source: string }

export default function RiskIntelligence() {
  const [tab, setTab] = useState<"account" | "simulator" | "compliance" | "market">("account");
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: async () => (await api.get<{ items: Profile[] }>("/risk/profiles")).items });
  const [pid, setPid] = useState("mfp-signature");
  const [size, setSize] = useState(50_000);
  const [live, setLive] = useState<LiveRules | null>(null);
  const profile = profiles.data?.find((p) => p.id === pid);
  const rules: Rules | undefined = live?.params ?? profile?.params;
  const useLive = (r: LiveRules) => { setLive(r); setSize(r.size); setTab("simulator"); };
  return (
    <div>
      <PageHeader title="Account & rules"
        lede="Your MyFundedPerps account through the API (read-only), your trading history, and the evaluation simulator." />
      <Panel className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          {live ? (
            <div className="flex items-center gap-2 text-sm text-ink">
              <StatusPill tone="good">live account rules</StatusPill><span className="font-mono">{live.label}</span>
              <Button size="sm" variant="ghost" onClick={() => setLive(null)}>Use a plan profile instead</Button>
            </div>
          ) : (
            <>
              <Field label="Rule profile">
                <Select value={pid} onChange={(e) => setPid(e.target.value)} className="min-w-72">
                  {(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </Select>
              </Field>
              <Field label="Account size (USD)"><Input type="number" min={1000} step={1000} value={size} onChange={(e) => setSize(Number(e.target.value))} className="w-36" /></Field>
            </>
          )}
          {rules ? (
            <div className="flex flex-wrap gap-2 text-xs">
              <StatusPill tone="neutral">target {rules.profit_target_pct ? pct(Number(rules.profit_target_pct), 0) : "none"}</StatusPill>
              <StatusPill tone="neutral">{String(rules.drawdown_type)} drawdown {pct(Number(rules.max_drawdown_pct), 0)}</StatusPill>
              <StatusPill tone="neutral">daily loss {rules.daily_loss_pct ? pct(Number(rules.daily_loss_pct), 0) : "none"}</StatusPill>
              <StatusPill tone="neutral">commission {pct(Number(rules.commission_rate_per_fill), 2)} / fill</StatusPill>
              {!live && profile ? (profile.verified ? <StatusPill tone="good">official rules · {profile.source.retrieved_at}</StatusPill> : <StatusPill tone="warning">unverified</StatusPill>) : null}
            </div>
          ) : null}
        </div>
        {!live && profile?.source.sources?.length ? (
          <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
            {profile.source.sources.map((src) => {
              const url = src.match(/https?:\/\/\S+/)?.[0];
              const rest = url ? src.replace(url, "").replace(/^\s*\((official|unofficial)\):?\s*/, "").trim() : src;
              const name = url ? url.replace(/\.md$/, "").split("/").pop()?.replace(/-/g, " ") : null;
              return <span key={src} className="mr-3 inline-block">{url ? <a href={url} target="_blank" rel="noreferrer" className="text-accent underline underline-offset-2">{name}</a> : null}{rest ? ` ${rest}` : ""}</span>;
            })}
            {profile.source.notes ? <span className="block">{profile.source.notes}</span> : null}
          </p>
        ) : null}
      </Panel>
      <div className="mb-4"><Tabs value={tab} onChange={setTab} tabs={[{ id: "account", label: "Live account (API)" }, { id: "simulator", label: "Evaluation simulator" }, { id: "compliance", label: "Rule compliance" }, { id: "market", label: "Market tail risk" }]} /></div>
      {tab === "account" ? <LiveAccount onUseRules={useLive} /> : null}
      {tab === "simulator" ? <Simulator pid={pid} size={size} params={live?.params} /> : null}
      {tab === "compliance" ? <Compliance pid={pid} size={size} params={live?.params} /> : null}
      {tab === "market" ? <MarketTail /> : null}
    </div>
  );
}

function usedTone(share: number | null | undefined): "good" | "warning" | "critical" | undefined {
  if (share === null || share === undefined) return undefined;
  return share >= 0.6 ? "critical" : share >= 0.4 ? "warning" : "good";
}

function LimitBar({ label, l }: { label: string; l: Limit }) {
  if (l.limit === null || l.used_share === null) return <p className="text-xs text-ink-3">{label}: no limit on this account</p>;
  const used = Math.max(0, Math.min(1, l.used_share));
  const tone = usedTone(used);
  const color = tone === "critical" ? "bg-critical" : tone === "warning" ? "bg-warning" : "bg-good";
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs"><span className="text-ink-2">{label}</span><span className="num text-ink">{pct(used, 1)} used · {usd(l.room ?? 0)} left of {usd(l.limit)}</span></div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-surface-3" role="meter" aria-label={label} aria-valuenow={Math.round(used * 100)} aria-valuemin={0} aria-valuemax={100}>
        <div className={`h-full ${color}`} style={{ width: `${used * 100}%` }} />
      </div>
    </div>
  );
}

interface HistGroup { key: string | number; trades: number; net: number; win_rate: number }
interface HistSummary { trades: number; win_rate: number | null; net_pnl: number; avg_win: number | null; avg_loss: number | null; profit_factor: number | null; expectancy_usd: number | null; fees: number; gross_pnl: number; median_hold_hours: number | null; r_trades: number; mean_r: number | null; mean_r_ci95?: [number, number] }
interface HistTrade { market: string; side: string; opened_at: number; closed_at: number; entry_price: number; size: number; net: number; fees: number; r: number | null; r_basis: string | null; hours: number }
interface History {
  status: string; summary: HistSummary; fills_read: number; truncated: boolean; r_basis_without_stop: string; other_charges: number;
  equity: [number, number][]; max_drawdown_realized: number;
  compliance: { status: string; breaches: Array<{ rule: string; message: string }>; closest_to_daily_floor: number | null; closest_to_drawdown_floor: number; trading_days: number } | null;
  by_market: HistGroup[]; by_side: HistGroup[]; by_hour_ny: HistGroup[]; by_weekday: HistGroup[]; trades: HistTrade[];
  simulation: { levels: Level[]; best_risk_per_trade: number; best_p_pass: number; trades_per_day: number; note: string } | null;
  simulation_needs: string | null; limitations: string[];
  discipline?: Discipline;
}

function TradingHistory({ credential, accountId }: { credential: () => Promise<string>; accountId: string }) {
  const [riskAmount, setRiskAmount] = useState("");
  const h = useMutation({ mutationFn: async () => api.post<History>("/risk/mfp/history", { api_key: await credential(), account_id: accountId, risk_amount: riskAmount ? Number(riskAmount) : undefined }) });
  const v = h.data;
  return (
    <div className="mt-4 border-t border-line pt-4">
      <div className="flex flex-wrap items-end gap-3">
        <Button variant="primary" onClick={() => h.mutate()} disabled={h.isPending}>{h.isPending ? "Reading your fills…" : "Analyse my trading history"}</Button>
        <Field label="1 R in USD (optional)" hint="Used for trades without an attached stop"><Input type="number" min={1} value={riskAmount} onChange={(e) => setRiskAmount(e.target.value)} className="w-40" placeholder="auto" /></Field>
      </div>
      {h.isError ? <div className="mt-3"><ErrorState error={h.error} /></div> : null}
      {h.isPending ? <div className="mt-3"><Skeleton h={220} /></div> : v ? (
        <div className="mt-4 space-y-4">
          {v.summary.trades === 0 ? <EmptyState title="No closed trades yet on this account" /> : (
            <>
              <Grid cols={4}>
                <Stat label="Closed trades" status="observed" value={v.summary.trades} hint={`${v.fills_read} fills read${v.truncated ? " (latest 5,000)" : ""}`} />
                <Stat label="Win rate" status="calculated" value={pct(v.summary.win_rate, 0)} hint={`avg win ${v.summary.avg_win === null ? "—" : usd(v.summary.avg_win)} · avg loss ${v.summary.avg_loss === null ? "—" : usd(v.summary.avg_loss)}`} />
                <Stat label="Net result" status="calculated" tone={v.summary.net_pnl >= 0 ? "good" : "critical"} value={usd(v.summary.net_pnl)} hint={`${usd(v.summary.expectancy_usd ?? 0)} per trade · profit factor ${v.summary.profit_factor ?? "—"}`} />
                <Stat label="Result per trade" status="calculated" value={v.summary.mean_r === null ? "—" : `${v.summary.mean_r.toFixed(2)} R`} hint={v.summary.mean_r_ci95 ? `95 % CI ${v.summary.mean_r_ci95[0].toFixed(2)} … ${v.summary.mean_r_ci95[1].toFixed(2)} R` : `${v.summary.r_trades} trades with R`} />
              </Grid>
              <Grid cols={4}>
                <Stat label="Commissions paid" status="observed" value={usd(v.summary.fees)} hint={`gross P&L before commissions ${usd(v.summary.gross_pnl)}`} />
                <Stat label="Swap and other charges" status="calculated" value={usd(v.other_charges)} hint="balance minus realized P&L and commissions" />
                <Stat label="Largest realized drawdown" status="calculated" value={usd(v.max_drawdown_realized)} />
                <Stat label="Closest to the daily floor" status="calculated" tone={v.compliance?.closest_to_daily_floor !== null && v.compliance?.closest_to_daily_floor !== undefined && v.compliance.closest_to_daily_floor < 0 ? "critical" : undefined} value={v.compliance?.closest_to_daily_floor === null || v.compliance?.closest_to_daily_floor === undefined ? "—" : usd(v.compliance.closest_to_daily_floor)} hint={`drawdown floor: closest ${v.compliance ? usd(v.compliance.closest_to_drawdown_floor) : "—"}`} />
              </Grid>
              {v.discipline ? <DisciplinePanel d={v.discipline} /> : null}
              <Grid cols={2}>
                <Panel title="Realized equity" subtitle="At each closing fill (open P&L between fills is not available)">
                  <LineChart yFormat={(x) => usd(x)} series={[{ id: "eq", label: "Realized equity", points: v.equity, color: SERIES[0] }]} />
                </Panel>
                <Panel title="Where you win and lose" subtitle="Net result after commissions">
                  <Table dense head={["Market", "Trades", "Win rate", "Net"]} rows={v.by_market.map((g) => [String(g.key), g.trades, pct(g.win_rate, 0), usd(g.net)])} />
                  <div className="mt-3"><Table dense head={["Side", "Trades", "Win rate", "Net"]} rows={v.by_side.map((g) => [String(g.key), g.trades, pct(g.win_rate, 0), usd(g.net)])} /></div>
                </Panel>
              </Grid>
              <Grid cols={2}>
                <Panel title="By opening hour (New York)"><Table dense head={["Hour", "Trades", "Win rate", "Net"]} rows={v.by_hour_ny.map((g) => [`${String(g.key).padStart(2, "0")}:00`, g.trades, pct(g.win_rate, 0), usd(g.net)])} /></Panel>
                <Panel title="By weekday (New York)"><Table dense head={["Day", "Trades", "Win rate", "Net"]} rows={v.by_weekday.map((g) => [String(g.key), g.trades, pct(g.win_rate, 0), usd(g.net)])} /></Panel>
              </Grid>
              <Panel title="Your evaluation odds from your own trades" subtitle="Your R-multiples resampled under this account's rules (commissions already included)">
                {v.simulation ? (
                  <>
                    <p className="mb-2 text-sm text-ink">Best: <span className="num">{pct(v.simulation.best_p_pass)}</span> pass probability at <span className="num">{pct(v.simulation.best_risk_per_trade, 2)}</span> risk per trade ({v.simulation.trades_per_day} trades per day).</p>
                    <Table dense head={["Risk / trade", "P(pass)", "Fail daily", "Fail drawdown", "Unresolved"]} rows={v.simulation.levels.map((l) => [pct(l.risk_per_trade, 2), pct(l.p_pass), pct(l.p_fail_daily), pct(l.p_fail_drawdown), pct(l.p_unresolved)])} />
                    <p className="mt-2 text-[11px] text-st-simulated">Simulated: assumes future trades resemble past ones. Not a prediction.</p>
                  </>
                ) : <p className="text-xs text-ink-3">Needs {v.simulation_needs}. You have {v.summary.r_trades}.</p>}
              </Panel>
              <Panel title="Recent trades">
                <Table dense head={["Closed", "Market", "Side", "Size", "Hours", "Net", "R"]} rows={v.trades.slice(0, 20).map((t) => [date(t.closed_at, true), t.market, t.side, num(t.size, 3), num(t.hours, 1), usd(t.net), t.r === null ? "—" : `${t.r.toFixed(2)}${t.r_basis === "attached_stop" ? "" : "*"}`])} />
                <p className="mt-2 text-[11px] text-ink-3">* R estimated without an attached stop ({v.r_basis_without_stop.replace(/_/g, " ")}). {v.limitations.join(" ")}</p>
              </Panel>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}

function LiveAccount({ onUseRules }: { onUseRules: (r: LiveRules) => void }) {
  const mfp = useMfpConnection();
  const { key, setKey } = mfp;
  const snap = useMutation({ mutationFn: async () => api.post<MfpSnapshot>("/risk/mfp/snapshot", { api_key: await mfp.credential() }) });
  const valid = mfp.ready;
  return (
    <>
      <Panel className="mb-4" title="Connect a MyFundedPerps account" subtitle="Read-only: Pajoru only sends GET requests through the official API. The key is sent once and held in the server's memory, never on disk or in logs; this page keeps only a connection token that expires after an hour unused.">
        <form onSubmit={(e) => { e.preventDefault(); if (valid) snap.mutate(); }} className="flex flex-wrap items-end gap-3">
          <Field label="API key" hint="Settings → API Keys on MyFundedPerps. A Read Only key is enough; fp_test_ keys reach sandbox accounts.">
            <Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder={mfp.placeholder} className="w-96" />
          </Field>
          <Button type="submit" variant="primary" disabled={!valid || snap.isPending}>{snap.isPending ? "Connecting…" : "Connect"}</Button>
        </form>
        {snap.isError ? <div className="mt-3"><ErrorState error={snap.error} /></div> : null}
      </Panel>
      {snap.isPending ? <Skeleton h={260} /> : !snap.data ? (
        <EmptyState title="Connect an account to see its live risk" detail="Equity, how much of today's loss limit is left (it resets at midnight New York), room to the static drawdown floor, and the account's own rules." />
      ) : snap.data.accounts.length === 0 ? <EmptyState title="This key reaches no active account" /> : snap.data.accounts.map((a) => (
        <Panel key={a.id} className="mb-4" title={`${a.account_number} · ${a.name}`}
          subtitle={`${snap.data.environment === "sandbox" ? "Sandbox (simulated balance)" : "Live challenge account"} · ${a.stage} · ${a.status} · observed ${date(a.observed_at, true)}`}
          actions={<StatusBadge status="observed" />}>
          <Grid cols={4} className="mb-4">
            <Stat label="Equity" status="observed" value={a.equity === null ? "—" : usd(a.equity)} hint={`starting balance ${usd(a.starting_balance)}`} />
            <Stat label="Daily loss left" status="observed" tone={usedTone(a.daily_loss.used_share)} value={a.daily_loss.room === null ? "no limit" : usd(a.daily_loss.room)} hint={a.daily_loss.limit ? `of ${usd(a.daily_loss.limit)} · resets midnight New York` : undefined} />
            <Stat label="Drawdown left" status="observed" tone={usedTone(a.max_drawdown.used_share)} value={a.max_drawdown.room === null ? "—" : usd(a.max_drawdown.room)} hint={`floor ${a.max_drawdown.floor === null ? "—" : usd(a.max_drawdown.floor)}`} />
            <Stat label="Profit to target" status="observed" value={a.profit.remaining === null ? "—" : usd(a.profit.remaining)} hint={a.profit.target ? `target ${usd(a.profit.target)}` : undefined} />
          </Grid>
          <div className="mb-4 space-y-3">
            <LimitBar label="Daily loss limit used today" l={a.daily_loss} />
            <LimitBar label="Static drawdown used" l={a.max_drawdown} />
          </div>
          <Grid cols={2}>
            <Table dense head={["Account rule", "Value"]} rows={[
              ["Profit target", a.rules.profit_target_pct ? pct(Number(a.rules.profit_target_pct), 0) : "none"],
              ["Daily loss limit", a.rules.daily_loss_pct ? `${pct(Number(a.rules.daily_loss_pct), 0)} of starting balance, from start-of-day equity` : "none"],
              ["Maximum drawdown", `${pct(Number(a.rules.max_drawdown_pct), 0)} ${a.rules.drawdown_type}`],
              ["Daily reset", `00:00 ${a.rules.daily_reset_timezone}`],
              ["Commission", `${pct(Number(a.rules.commission_rate_per_fill), 2)} per fill`],
              ["Trading", a.policy.manual_trading_blocked ? "blocked" : a.policy.opening_exposure_restricted ? "opening restricted" : "allowed"],
            ]} />
            <div>
              <Table dense head={["Open position", "Side", "Size", "Entry"]} rows={a.open_positions.map((p) => [p.symbol, p.side, num(p.size, 3), num(p.entry_price, 2)])} empty="No open positions" />
              <div className="mt-3"><Button variant="primary" onClick={() => onUseRules({ label: a.account_number, params: a.rules, size: a.starting_balance })}>Simulate the evaluation with this account&apos;s rules</Button></div>
            </div>
          </Grid>
          <p className="mt-3 text-[11px] text-ink-3">{snap.data.source}</p>
          <TradingHistory credential={mfp.credential} accountId={a.id} />
        </Panel>
      ))}
    </>
  );
}

function Simulator({ pid, size, params }: { pid: string; size: number; params?: Rules }) {
  const [winRate, setWinRate] = useState(0.45);
  const [rr, setRr] = useState(1.8);
  const [tpd, setTpd] = useState(3);
  const [stop, setStop] = useState(0.01);
  const [days, setDays] = useState(60);
  const [hold, setHold] = useState(4);
  const run = useMutation({
    mutationFn: () => api.post<Result<Challenge>>("/risk/prop-challenge", {
      ...(params ? { params } : { profile_id: pid }), account_size: size, n_paths: 4000, max_days: days, seed: 1,
      model: { kind: "parametric", win_rate: winRate, reward_risk: rr, trades_per_day: tpd, stop_distance_pct: stop, hold_hours: hold },
      risk_grid: [0.0025, 0.005, 0.0075, 0.01, 0.0125, 0.015, 0.02, 0.025, 0.03],
    }),
  });
  const expectancy = winRate * rr - (1 - winRate);
  const v = run.data?.value;
  const curve = (key: "p_pass" | "p_fail_daily" | "p_fail_drawdown") => (v?.levels ?? []).map((l) => [l.risk_per_trade, l[key]] as [number, number]);
  return (
    <>
      <Panel className="mb-4" title="Assumed trade model" subtitle="The edge is an input, not a finding: the simulator answers 'if my trades look like this, how does sizing change my odds?'">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-7">
          <Field label="Win rate"><Input type="number" min={0.05} max={0.95} step={0.01} value={winRate} onChange={(e) => setWinRate(Number(e.target.value))} /></Field>
          <Field label="Reward : risk"><Input type="number" min={0.2} max={10} step={0.1} value={rr} onChange={(e) => setRr(Number(e.target.value))} /></Field>
          <Field label="Trades / day"><Input type="number" min={0.2} max={50} step={0.5} value={tpd} onChange={(e) => setTpd(Number(e.target.value))} /></Field>
          <Field label="Stop distance"><Input type="number" min={0.001} max={0.2} step={0.001} value={stop} onChange={(e) => setStop(Number(e.target.value))} /></Field>
          <Field label="Max days"><Input type="number" min={5} max={365} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
          <Field label="Avg hold (hours)" hint="for the swap cost"><Input type="number" min={0} max={720} step={1} value={hold} onChange={(e) => setHold(Number(e.target.value))} /></Field>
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

function Compliance({ pid, size, params }: { pid: string; size: number; params?: Rules }) {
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
      return api.post<Result<EquityReport>>("/risk/analyze-equity", { equity, ...(params ? { params } : { profile_id: pid }), account_size: size });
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

interface Discipline {
  trades: number; min_group: number;
  quick_reentry: { minutes: number; count: number; mean_r: number | null; net: number; rest_mean_r: number | null; verdict: string; gap_r: number | null };
  after_loss: { count: number; mean_r: number | null; after_win_count: number; after_win_mean_r: number | null; verdict: string; gap_r: number | null; size_ratio: number | null };
  streaks: { longest_losing: number; longest_winning: number };
}

const rFmt = (x: number | null) => (x === null ? "—" : `${x >= 0 ? "+" : ""}${x.toFixed(2)} R`);
function Verdict({ verdict, min }: { verdict: string; min: number }) {
  const map: Record<string, [string, string]> = {
    worse: ["costs you", "text-critical border-critical/40"],
    better: ["no harm seen", "text-good border-good/40"],
    similar: ["no clear difference", "text-ink-2 border-line-strong"],
    too_few: [`needs ${min}+ trades each side`, "text-ink-3 border-line-strong"],
  };
  const [label, cls] = map[verdict] ?? [verdict, "text-ink-3 border-line-strong"];
  return <span className={`inline-flex rounded-[3px] border px-1.5 py-0.5 text-[11px] ${cls}`}>{label}</span>;
}

/** What happens after a loss, read from the fills: the habits that end evaluations. */
function DisciplinePanel({ d }: { d: Discipline }) {
  const q = d.quick_reentry, a = d.after_loss;
  const ratio = a.size_ratio;
  return (
    <Panel title="Discipline checks" subtitle={`What you do after a loss, from your ${d.trades} closed trades. Plain counts and averages; a comparison needs ${d.min_group} trades on each side.`}
      actions={<span className="text-[11px] text-st-calculated">calculated</span>}>
      <div className="grid gap-4 md:grid-cols-3">
        <div className="frame rounded-[var(--radius-panel)] border border-line p-4">
          <div className="flex items-center justify-between gap-2"><p className="label">Back in within {q.minutes} min of a loss</p><Verdict verdict={q.verdict} min={d.min_group} /></div>
          <p className="num mt-2 text-[26px] leading-none text-ink">{q.count}<span className="ml-1 text-sm text-ink-3">trades</span></p>
          <p className="mt-2 text-[12.5px] leading-relaxed text-ink-2">They averaged <span className="num text-ink">{rFmt(q.mean_r)}</span> ({usd(q.net)} in all), against <span className="num text-ink">{rFmt(q.rest_mean_r)}</span> for every other trade.</p>
        </div>
        <div className="frame rounded-[var(--radius-panel)] border border-line p-4">
          <div className="flex items-center justify-between gap-2"><p className="label">Size after a loss</p>
            {ratio === null ? <Verdict verdict="too_few" min={d.min_group} /> : <span className={`inline-flex rounded-[3px] border px-1.5 py-0.5 text-[11px] ${ratio > 1.2 ? "border-critical/40 text-critical" : "border-good/40 text-good"}`}>{ratio > 1.2 ? "sizing up" : "steady"}</span>}</div>
          <p className="num mt-2 text-[26px] leading-none text-ink">{ratio === null ? "—" : `×${ratio.toFixed(2)}`}</p>
          <p className="mt-2 text-[12.5px] leading-relaxed text-ink-2">Median risk on the trade after a loss, against the trade after a win ({a.count} and {a.after_win_count} trades). Above ×1.2 means you press after losing.</p>
        </div>
        <div className="frame rounded-[var(--radius-panel)] border border-line p-4">
          <div className="flex items-center justify-between gap-2"><p className="label">Trades after a loss</p><Verdict verdict={a.verdict} min={d.min_group} /></div>
          <p className="num mt-2 text-[26px] leading-none text-ink">{rFmt(a.mean_r)}</p>
          <p className="mt-2 text-[12.5px] leading-relaxed text-ink-2">Average after a loss, against <span className="num text-ink">{rFmt(a.after_win_mean_r)}</span> after a win. Longest runs: <span className="num text-critical">{d.streaks.longest_losing}</span> losses, <span className="num text-good">{d.streaks.longest_winning}</span> wins in a row.</p>
        </div>
      </div>
    </Panel>
  );
}
