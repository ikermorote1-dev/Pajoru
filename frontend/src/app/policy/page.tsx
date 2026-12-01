"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { LineChart } from "@/components/charts";
import { PolicyMap } from "@/components/charts/PolicyMap";
import { Button, EmptyState, ErrorState, Field, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, Table, Tabs, TextArea } from "@/components/ui";
import { useMfpConnection } from "@/lib/mfp";
import { api, type Result } from "@/lib/api";
import { usd } from "@/lib/format";

interface Sim { p_pass: number; se: number; p_fail_daily: number; p_fail_drawdown: number; p_unresolved: number; avg_trades: number; avg_risk: number }
interface PolicyValue {
  grid: { step: number; equity: number[]; exact_thresholds: boolean };
  actions: number[];
  fee_per_risk: number;
  expectancy_r: number;
  expectancy_after_costs_r: number;
  outcomes: { r: number[]; p: number[] };
  optimal: Sim & { p_pass_dp: number };
  best_fixed: Sim & { risk: number };
  fixed_curve: Array<{ risk: number; p_pass: number; se: number }>;
  start_of_day: { risk: Array<Array<number | null>>; p_pass: number[][] };
  day_slice: { trades_left: number; s_values: number[]; risk: Array<Array<number | null>> };
  now: null | { state: "active" | "passed" | "breached"; risk: number | null; risk_usd?: number; equity_rel?: number; day_start_rel?: number; trades_left_today?: number; p_pass_dp?: number; p_pass_mc?: number; se?: number };
  inputs: { trades_per_day: number; days: number; target: number; drawdown: number; daily_loss: number | null; account_size: number; source: string | null };
  sensitivity: Array<{ win_shift: number; optimal_policy: number; best_fixed: number }>;
  account?: { environment: string; account_number: string | null; trades: number; trades_today?: number; uses_own_trades: boolean; own_trades_unusable?: string; assumed_trades?: number; own_expectancy_r?: number;
    funding?: { challenge_price: number | null; spent_all_accounts: number | null; payouts_all_accounts: number | null; accounts: number | null } };
}
interface Profile { id: string; name: string }
type Source = "manual" | "paste" | "mfp";

const p1 = (v: number) => `${(v * 100).toFixed(1)} %`;
const r2 = (v: number) => `${(v * 100).toFixed(2)} %`;
const eqFmt = (v: number) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)} %`;

export default function RiskPolicyPage() {
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: async () => (await api.get<{ items: Profile[] }>("/risk/profiles")).items });
  const [profile, setProfile] = useState("mfp-signature");
  const [size, setSize] = useState(100_000);
  const [source, setSource] = useState<Source>("manual");
  const [win, setWin] = useState(42);
  const [payoff, setPayoff] = useState(1.8);
  const [paste, setPaste] = useState("");
  const mfp = useMfpConnection();
  const { key, setKey } = mfp;
  const [tpd, setTpd] = useState(3);
  const [days, setDays] = useState(30);
  const [stopPct, setStopPct] = useState(1);
  const [hold, setHold] = useState(4);
  const [useNow, setUseNow] = useState(false);
  const [eqNow, setEqNow] = useState(0);
  const [dayNow, setDayNow] = useState(0);
  const [leftNow, setLeftNow] = useState(3);

  const pasted = paste.split(/[\s,;]+/).filter(Boolean).map(Number).filter((x) => Number.isFinite(x));
  const keyOk = mfp.ready;
  const ready = source === "mfp" ? keyOk : source === "paste" ? pasted.length >= 10 : true;

  const run = useMutation({
    mutationFn: async () => {
      const body: Record<string, unknown> = { profile_id: profile, account_size: size, trades_per_day: tpd, days, stop_distance_pct: stopPct / 100, hold_hours: hold };
      if (source === "manual") Object.assign(body, { win_rate: win / 100, payoff });
      if (source === "paste") Object.assign(body, { r_multiples: pasted, costs_in_trades: true });
      if (source === "mfp") Object.assign(body, { mfp: { api_key: await mfp.credential() }, win_rate: win / 100, payoff });
      if (source !== "mfp" && useNow) body.now = { equity_pct: eqNow / 100, day_pnl_pct: dayNow / 100, trades_left_today: Math.min(leftNow, tpd) };
      return api.post<Result<PolicyValue>>("/risk/policy", body);
    },
  });
  const res = run.data;
  const v = res?.value;

  return (
    <div>
      <PageHeader title="Risk policy"
        lede="How much to risk on the next trade, depending on where the account stands today. Solved for your rules by dynamic programming, then checked by simulation." />

      <Panel className="mb-4" title="Rules and edge" subtitle={source === "mfp" ? "Rules, trades and today's position come from the account." : "The edge is what one trade is worth: how often it wins and how much a win pays per unit of risk."}>
        <Tabs tabs={[{ id: "manual" as Source, label: "Win rate and payoff" }, { id: "paste" as Source, label: "Paste R-multiples" }, { id: "mfp" as Source, label: "My MyFundedPerps account" }]} value={source} onChange={setSource} />
        <form className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4" onSubmit={(e) => { e.preventDefault(); if (ready) run.mutate(); }}>
          {source !== "mfp" ? (
            <>
              <Field label="Evaluation rules"><Select value={profile} onChange={(e) => setProfile(e.target.value)}>{(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
              <Field label="Account size (USD)"><Input type="number" min={1000} step={1000} value={size} onChange={(e) => setSize(Number(e.target.value))} /></Field>
            </>
          ) : (
            <div className="col-span-2">
              <Field label="API key" hint="Read Only is enough. Sent once and held on the server; the page keeps only a token.">
                <Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder={mfp.placeholder} />
              </Field>
            </div>
          )}
          {source === "manual" || source === "mfp" ? (
            <>
              <Field label={source === "mfp" ? "Win rate % (if under 20 trades)" : "Win rate %"}><Input type="number" min={1} max={99} step={1} value={win} onChange={(e) => setWin(Number(e.target.value))} /></Field>
              <Field label="Payoff" hint="average win ÷ average loss"><Input type="number" min={0.1} max={20} step={0.1} value={payoff} onChange={(e) => setPayoff(Number(e.target.value))} /></Field>
            </>
          ) : null}
          {source === "paste" ? (
            <div className="col-span-2">
              <Field label="R-multiples, one per trade, costs included" hint="at least 10 trades">
                <TextArea rows={2} value={paste} onChange={(e) => setPaste(e.target.value)} placeholder="2.1, -1, -1, 0.4, -1, 2 …" />
              </Field>
            </div>
          ) : null}
          <Field label="Trades a day" hint="opportunities; any can be skipped"><Input type="number" min={1} max={10} step={1} value={tpd} onChange={(e) => setTpd(Number(e.target.value))} /></Field>
          <Field label="Days to pass" hint="the horizon you give yourself"><Input type="number" min={1} max={120} step={1} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
          <Field label="Stop distance %" hint={source === "manual" ? "sets the commission per unit of risk" : source === "mfp" ? "used only with fewer than 20 usable trades" : "not used: costs are in the trades"}><Input type="number" min={0.05} max={50} step={0.05} value={stopPct} onChange={(e) => setStopPct(Number(e.target.value))} disabled={source === "paste"} /></Field>
          <Field label="Average hold (hours)" hint={source === "manual" ? "for the swap" : source === "mfp" ? "used only with fewer than 20 usable trades" : "not used: costs are in the trades"}><Input type="number" min={0} max={720} step={1} value={hold} onChange={(e) => setHold(Number(e.target.value))} disabled={source === "paste"} /></Field>
          {source !== "mfp" ? (
            <div className="col-span-2 flex flex-wrap items-end gap-3 md:col-span-4">
              <label className="flex items-center gap-2 pb-2 text-xs text-ink-2"><input type="checkbox" checked={useNow} onChange={(e) => setUseNow(e.target.checked)} /> I am already trading this evaluation</label>
              {useNow ? (
                <>
                  <Field label="Equity vs start %"><Input type="number" step={0.1} value={eqNow} onChange={(e) => setEqNow(Number(e.target.value))} className="w-28" /></Field>
                  <Field label="Today's result %"><Input type="number" step={0.1} value={dayNow} onChange={(e) => setDayNow(Number(e.target.value))} className="w-28" /></Field>
                  <Field label="Trades left today"><Input type="number" min={1} max={10} step={1} value={leftNow} onChange={(e) => setLeftNow(Number(e.target.value))} className="w-24" /></Field>
                </>
              ) : null}
            </div>
          ) : null}
          <div className="col-span-2 flex items-end md:col-span-4">
            <Button type="submit" variant="primary" disabled={!ready || run.isPending}>{run.isPending ? "Solving…" : "Solve"}</Button>
          </div>
        </form>
      </Panel>

      {run.isError ? <ErrorState error={run.error} /> : null}
      {run.isPending ? <Skeleton h={520} /> : !v || !res ? (
        <EmptyState title="Set your rules and edge, then solve"
          detail="Pajoru works backwards from the last day you allow, finding at every equity level and every trade of the day the risk that gives the best chance of passing. It takes a few seconds." />
      ) : <PolicyResult res={res} v={v} />}
      <Robustness />
    </div>
  );
}

interface RobustnessCell { win_rate: number; history_trades: number; policy: number; best_fixed: number; gain: number; gain_se: number; share_policy_at_least_fixed: number; oracle_policy: number; oracle_fixed: number }

/** The shipped study: both rules see the same estimated edge, both are scored on the true one. */
function Robustness() {
  const q = useQuery({ queryKey: ["policy-robustness"], queryFn: () => api.get<{ cells: RobustnessCell[]; reps: number; n_paths: number; payoff: number; days: number; trades_per_day: number }>("/risk/policy/robustness"), staleTime: Infinity, retry: false });
  const r = q.data;
  if (!r) return null;
  const total = r.cells.length * r.reps;
  const wins = Math.round(r.cells.reduce((a, c) => a + c.share_policy_at_least_fixed * r.reps, 0));
  return (
    <Panel className="mt-4" title="Does it still work when you only estimate your edge?"
      subtitle={`A trader knows their edge only from their own trades. Each row draws that many trades from the true edge, solves the policy and picks the best fixed risk from those trades alone, then scores both on the true edge. ${r.reps} random histories per row, Signature rules, payoff ${r.payoff}, up to ${r.trades_per_day} trades a day, ${r.days} days.`}>
      <p className="mb-3 text-sm text-ink-2">The policy was never more than 1 point behind the fixed risk in <span className="num font-semibold text-ink">{wins} of {total}</span> histories, and was ahead by <span className="num font-semibold text-good">{`+${Math.round(Math.min(...r.cells.map((c) => c.gain)) * 100)} to +${Math.round(Math.max(...r.cells.map((c) => c.gain)) * 100)} points`}</span> on average.</p>
      <Table dense head={["True win rate", "Trades known", "Policy", "Best fixed risk", "Gain", "Policy with the true edge"]} rows={r.cells.map((c) => [
        p1(c.win_rate), String(c.history_trades),
        <span key="p" className="num text-ink">{p1(c.policy)}</span>,
        <span key="f" className="num">{p1(c.best_fixed)}</span>,
        <span key="g" className="num text-good">{`+${(c.gain * 100).toFixed(1)} pts ± ${(196 * c.gain_se).toFixed(1)}`}</span>,
        <span key="o" className="num text-ink-3">{p1(c.oracle_policy)}</span>,
      ])} />
      <p className="mt-2 text-[11px] text-ink-3">Simulated. Only the win rate is uncertain here; real trades also vary in size, which the pasted R-multiples and account modes capture. Reproduce with <code className="font-mono">nexus policy-robustness</code>.</p>
    </Panel>
  );
}

function PolicyResult({ res, v }: { res: Result<PolicyValue>; v: PolicyValue }) {
  const gain = v.optimal.p_pass - v.best_fixed.p_pass;
  const days = v.start_of_day.risk.length;
  const eq = v.grid.equity;
  // rows strictly between the drawdown floor and the target
  const rows = useMemo(() => eq.map((_, i) => i).filter((i) => i > 0 && i < eq.length - 1), [eq]);
  const dayMap = useMemo(() => rows.map((i) => Array.from({ length: days }, (_, d) => v.start_of_day.risk[d][i])), [rows, days, v]);
  const dayOdds = useMemo(() => rows.map((i) => Array.from({ length: days }, (_, d) => v.start_of_day.p_pass[d][i])), [rows, days, v]);
  const sliceRows = useMemo(() => rows.filter((i) => v.day_slice.risk[i].some((x) => x !== null)), [rows, v]);
  const now = v.now;
  return (
    <>
      {now?.state === "active" && now.risk !== null && now.risk !== undefined ? (
        <div className="mb-4 rounded-[var(--radius-panel)] border border-accent/50 bg-accent/[0.06] px-5 py-4">
          <div className="text-xs text-ink-3">Next trade{v.account ? ` · account ${v.account.account_number ?? ""}` : ""}</div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-6 gap-y-1">
            <span className="num text-[32px] font-semibold tracking-tight text-ink">{now.risk === 0 ? "Skip it" : `Risk ${r2(now.risk)}`}</span>
            {now.risk ? <span className="text-lg text-ink-2"><span className="num text-ink">{usd(now.risk_usd)}</span> at the stop</span> : null}
            <span className="text-sm text-ink-2">chance of passing from here <span className="num text-ink">{p1(now.p_pass_mc ?? 0)}</span> ± {p1(1.96 * (now.se ?? 0))}</span>
          </div>
          <div className="mt-1 text-xs text-ink-3">Equity {eqFmt(now.equity_rel ?? 0)} vs start, today {eqFmt((now.equity_rel ?? 0) - (now.day_start_rel ?? 0))}, {now.trades_left_today} trade{now.trades_left_today === 1 ? "" : "s"} left today.</div>
        </div>
      ) : now?.state === "breached" ? <div className="mb-4"><Notice tone="warning">The equity given is at or below a loss floor: the evaluation is already lost.</Notice></div>
        : now?.state === "passed" ? <div className="mb-4"><Notice>The equity given is at the target: the evaluation is passed.</Notice></div> : null}

      {v.account ? (
        <div className="mb-3"><Notice>
          {v.account.uses_own_trades
            ? `Edge from the account's own ${v.account.trades} closed trades, costs included. Today's position is read from the account.`
            : v.account.assumed_trades
              ? `Edge from the account's ${v.account.trades} closed trades (average ${v.account.own_expectancy_r?.toFixed(2)} R, costs included), topped up to 20 with ${v.account.assumed_trades} trades at the win rate and payoff you entered. Each new trade replaces one assumed trade. Today's position is read from the account.`
              : `${v.account.own_trades_unusable ? `The account's trades could not be used (${v.account.own_trades_unusable})` : "The account has no closed trades yet"}, so the win rate and payoff you entered are used. Rules and today's position come from the account.`}
        </Notice></div>
      ) : null}
      {res.warnings.map((w) => <div key={w} className="mb-3"><Notice tone="warning">{w}</Notice></div>)}

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Chance of passing, this policy" status="simulated" value={p1(v.optimal.p_pass)} hint={`± ${p1(1.96 * v.optimal.se)} · dynamic programme says ${p1(v.optimal.p_pass_dp)}`} />
        <Stat label="Best fixed risk" status="simulated" value={p1(v.best_fixed.p_pass)} hint={`always ${r2(v.best_fixed.risk)} per trade`} />
        <Stat label="Gain from adapting" status="simulated" tone={gain > 0 ? "good" : undefined} value={`${gain >= 0 ? "+" : ""}${(gain * 100).toFixed(1)} pts`}
          hint={res.uncertainty?.low != null && res.uncertainty?.high != null ? `95 % interval ${(res.uncertainty.low * 100).toFixed(1)} to ${(res.uncertainty.high * 100).toFixed(1)} pts` : undefined} />
        <Stat label="Edge after costs" status="calculated" tone={v.expectancy_after_costs_r > 0 ? undefined : "critical"} value={`${v.expectancy_after_costs_r >= 0 ? "+" : ""}${v.expectancy_after_costs_r.toFixed(3)} R`}
          hint={`costs ${v.fee_per_risk.toFixed(3)} R per trade`} />
      </div>

      <CheatSheet v={v} />

      <FundingCost v={v} />

      <Panel className="mb-4" title="What to risk at the start of each day"
        subtitle={`Rows are equity against the starting balance, columns the day of the evaluation. Up to ${v.inputs.trades_per_day} trades a day, ${days} days.`}>
        <PolicyMap values={dayMap} xs={Array.from({ length: days }, (_, d) => d + 1)} ys={rows.map((i) => eq[i])} levels={v.actions}
          xLabel="Day" yLabel="Equity vs start" xFormat={(d) => String(d)} yFormat={eqFmt}
          extra={{ label: "chance of passing", values: dayOdds, format: p1 }}
          hLines={[{ y: 0, label: "starting balance", tone: "muted" }]}
          marker={now?.state === "active" && now.equity_rel !== undefined ? { x: 1, y: now.equity_rel, label: "you" } : null}
          ariaLabel="Recommended risk per trade at the start of each day, by day and equity" />
        <p className="mt-3 max-w-3xl text-xs leading-relaxed text-ink-2">
          Read across a row to see how the advice changes as days run out, and up a column to see how it changes with profit.
          Near the floor the policy sizes down so one loss can&apos;t end the evaluation; close to the target it sizes so a single win finishes it.
          When time is short and the target is far, it has to take more risk.
        </p>
      </Panel>

      <div className="mb-4 grid gap-4 xl:grid-cols-2">
        <Panel title="Within a day" subtitle={`Day 1, with ${v.day_slice.trades_left} trade${v.day_slice.trades_left === 1 ? "" : "s"} left. The dashed line is a flat day; below it the day is losing, and the empty corner is the daily floor.`}>
          <PolicyMap values={sliceRows.map((i) => v.day_slice.risk[i])} xs={v.day_slice.s_values} ys={sliceRows.map((i) => eq[i])} levels={v.actions}
            xLabel="Equity at the start of the day" yLabel="Equity now" xFormat={eqFmt} yFormat={eqFmt} diagonal height={360}
            ariaLabel="Recommended risk by equity now and equity at the start of the day" />
        </Panel>
        <Panel title="Fixed risk against the policy" subtitle="Each point always risks the same amount, simulated with the same random draws. Drops appear where a few losses in one day reach the daily limit. The line across is the policy.">
          <LineChart xType="linear" height={330} zero
            xFormat={(x) => `${(x * 100).toFixed(2)} %`} yFormat={(y) => `${Math.round(y * 100)} %`}
            series={[
              { id: "fixed", label: "Fixed risk", points: v.fixed_curve.map((c) => [c.risk, c.p_pass]) },
              { id: "policy", label: "Policy", dashed: true, color: "#f2b544", points: [[v.fixed_curve[0]?.risk ?? 0, v.optimal.p_pass], [v.fixed_curve[v.fixed_curve.length - 1]?.risk ?? 0.03, v.optimal.p_pass]] },
            ]}
            bands={[{ id: "ci", label: "95 % interval", lo: v.fixed_curve.map((c) => [c.risk, Math.max(0, c.p_pass - 1.96 * c.se)]), hi: v.fixed_curve.map((c) => [c.risk, Math.min(1, c.p_pass + 1.96 * c.se)]) }]} />
        </Panel>
      </div>

      <div className="mb-4 grid gap-4 xl:grid-cols-2">
        <Panel title="If your edge is weaker or stronger" subtitle="The same policy and the same fixed risk, simulated with the win rate moved. The policy was solved for the edge you entered.">
          <Table head={["Win rate", "Policy", "Best fixed risk", "Difference"]} rows={v.sensitivity.map((s) => [
            s.win_shift === 0 ? "as entered" : `${s.win_shift > 0 ? "+" : ""}${Math.round(s.win_shift * 100)} pts`,
            <span key="p" className="num">{p1(s.optimal_policy)}</span>,
            <span key="f" className="num">{p1(s.best_fixed)}</span>,
            <span key="d" className={`num ${s.optimal_policy >= s.best_fixed ? "text-good" : "text-critical"}`}>{`${s.optimal_policy >= s.best_fixed ? "+" : ""}${((s.optimal_policy - s.best_fixed) * 100).toFixed(1)} pts`}</span>,
          ])} />
        </Panel>
        <Panel title="How the two runs end" subtitle={`${v.optimal.avg_trades.toFixed(0)} trades on average with the policy, ${v.best_fixed.avg_trades.toFixed(0)} with the fixed risk.`}>
          <Table head={["", "Policy", `Fixed ${r2(v.best_fixed.risk)}`]} rows={[
            ["Passed", <span key="a" className="num">{p1(v.optimal.p_pass)}</span>, <span key="b" className="num">{p1(v.best_fixed.p_pass)}</span>],
            ["Failed: daily loss", <span key="a" className="num">{p1(v.optimal.p_fail_daily)}</span>, <span key="b" className="num">{p1(v.best_fixed.p_fail_daily)}</span>],
            ["Failed: drawdown", <span key="a" className="num">{p1(v.optimal.p_fail_drawdown)}</span>, <span key="b" className="num">{p1(v.best_fixed.p_fail_drawdown)}</span>],
            ["Still open at the end", <span key="a" className="num">{p1(v.optimal.p_unresolved)}</span>, <span key="b" className="num">{p1(v.best_fixed.p_unresolved)}</span>],
            ["Average risk per trade", <span key="a" className="num">{r2(v.optimal.avg_risk)}</span>, <span key="b" className="num">{r2(v.best_fixed.risk)}</span>],
          ]} />
        </Panel>
      </div>

      <Panel title="How this is computed">
        <div className="grid gap-4 text-xs leading-relaxed text-ink-2 md:grid-cols-2">
          <p>
            The evaluation is a sequence of decisions. At each trade the state is your equity, your equity when the day started, the trades left today and the day.
            Starting from the last day and working backwards, Pajoru computes for every state the chance of passing under each risk level ({v.actions.filter((a) => a > 0).map((a) => `${(a * 100).toFixed(a < 0.01 ? 2 : 1)}`).join(", ")} % or skipping) and keeps the best. Equity is on a {r2(v.grid.step)} grid.
          </p>
          <p>
            The grid is a source of error, so the resulting policy is then run in a simulation with exact equity and the exact rules: {p1(v.optimal.p_pass)} there, against {p1(v.optimal.p_pass_dp)} in the dynamic programme.
            The comparison with a fixed risk uses the same random draws, and the best fixed risk is chosen on the simulation itself. The edge is assumed to be the same on every trade; check the table above for what happens if it isn&apos;t.
          </p>
        </div>
        <div className="mt-3"><Provenance result={res} /></div>
      </Panel>
    </>
  );
}

/** What getting funded costs: each attempt passes with the simulated chance, so attempts ≈ 1 / p. */
function FundingCost({ v }: { v: PolicyValue }) {
  const f = v.account?.funding;
  const [price, setPrice] = useState<number>(f?.challenge_price && f.challenge_price > 0 ? Math.round(f.challenge_price) : 0);
  const pPol = v.optimal.p_pass, pFix = v.best_fixed.p_pass;
  const cost = (p: number) => (p > 0.001 ? price / p : null);
  const cPol = cost(pPol), cFix = cost(pFix);
  const negative = v.expectancy_after_costs_r <= 0;
  const net = f && f.spent_all_accounts !== null && f.payouts_all_accounts !== null ? f.payouts_all_accounts - f.spent_all_accounts : null;
  return (
    <Panel className="mb-4" title="Is another evaluation worth paying for?" subtitle={`Each attempt passes with the simulated chance above, so on average you buy 1 ÷ chance attempts to get funded. ${v.inputs.days} days per attempt.`}>
      <div className="grid gap-4 md:grid-cols-[14rem_1fr]">
        <div>
          <Field label="Price of one evaluation (USD)" hint={f?.challenge_price ? "from your account's purchase" : "what you pay for this challenge"}>
            <Input type="number" min={0} step={1} value={price || ""} placeholder="e.g. your challenge price" onChange={(e) => setPrice(Number(e.target.value))} />
          </Field>
          {f ? (
            <p className="mt-3 text-xs leading-relaxed text-ink-3">
              Across your {f.accounts ?? "—"} account{f.accounts === 1 ? "" : "s"}: spent <span className="num text-ink">{usd(f.spent_all_accounts)}</span>, paid out <span className="num text-ink">{usd(f.payouts_all_accounts)}</span>
              {net !== null ? <>, net <span className={`num ${net >= 0 ? "text-good" : "text-critical"}`}>{net >= 0 ? "+" : "−"}{usd(Math.abs(net))}</span></> : null}.
            </p>
          ) : null}
        </div>
        <div>
          {negative ? (
            <p className="text-sm leading-relaxed text-critical">Your edge after costs is not positive. No sizing fixes that: each new evaluation is a bet you lose on average. Improve the strategy before paying for another attempt.</p>
          ) : null}
          <Table head={["", "Chance per attempt", "Attempts to get funded", "Expected cost"]} rows={[
            ["Risk policy", <span key="a" className="num text-ink">{p1(pPol)}</span>, <span key="b" className="num">{pPol > 0.001 ? (1 / pPol).toFixed(1) : "—"}</span>, <span key="c" className="num font-semibold text-ink">{price && cPol !== null ? usd(cPol) : "—"}</span>],
            [`Fixed ${r2(v.best_fixed.risk)}`, <span key="a" className="num">{p1(pFix)}</span>, <span key="b" className="num">{pFix > 0.001 ? (1 / pFix).toFixed(1) : "—"}</span>, <span key="c" className="num">{price && cFix !== null ? usd(cFix) : "—"}</span>],
          ]} />
          {price && cPol !== null && cFix !== null && cFix > cPol ? (
            <p className="mt-3 text-sm text-ink-2">Following the policy saves about <span className="num font-semibold text-good">{usd(cFix - cPol)}</span> per funded account, without trading any differently.</p>
          ) : !price ? <p className="mt-3 text-xs text-ink-3">Enter the price to see the cost in dollars.</p> : null}
        </div>
      </div>
    </Panel>
  );
}

/** The start-of-day policy on day 1 as a short card a trader can keep next to the chart. */
function CheatSheet({ v }: { v: PolicyValue }) {
  const [copied, setCopied] = useState(false);
  const eq = v.grid.equity;
  const { target, drawdown, account_size: size } = v.inputs;
  const levels = [-0.05, -0.04, -0.03, -0.02, -0.01, 0, 0.02, 0.04, 0.06, 0.08].filter((x) => x > -drawdown + 1e-9 && x < target - 1e-9);
  const rows = levels.map((x) => {
    let i = 0;
    for (let k = 0; k < eq.length; k++) if (Math.abs(eq[k] - x) < Math.abs(eq[i] - x)) i = k;
    return { x, risk: v.start_of_day.risk[0]?.[i] ?? null, p: v.start_of_day.p_pass[0]?.[i] ?? null };
  });
  const fmtX = (x: number) => (x === 0 ? "at the start" : `${x > 0 ? "+" : "−"}${(Math.abs(x) * 100).toFixed(0)}%`);
  const fmtR = (r: number | null) => (r === null ? "—" : r === 0 ? "skip" : `${(r * 100).toFixed(2)}% · ${usd(r * size)}`);
  const text = [
    `Pajoru risk card · target +${(target * 100).toFixed(0)}%, floor −${(drawdown * 100).toFixed(0)}%${v.inputs.daily_loss ? `, daily −${(v.inputs.daily_loss * 100).toFixed(0)}%` : ""} · up to ${v.inputs.trades_per_day} trades a day`,
    ...rows.map((r) => `${fmtX(r.x).padEnd(13)} risk ${fmtR(r.risk).padEnd(18)} chance of passing ${r.p === null ? "—" : `${(r.p * 100).toFixed(0)}%`}`),
    "First trade of the day. Simulated for the edge entered; not a forecast.",
  ].join("\n");
  return (
    <Panel className="print-card mb-4" title="Your risk card" subtitle="The policy in ten lines: what to risk on the first trade of a day, by where the account stands. Keep it next to the chart."
      actions={<>
        <Button size="sm" onClick={async () => { try { await navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { setCopied(false); } }}>{copied ? "Copied" : "Copy as text"}</Button>
        <Button size="sm" variant="ghost" onClick={() => window.print()}>Print</Button>
      </>}>
      <div className="grid gap-x-8 gap-y-0 sm:grid-cols-2">
        {rows.map((r) => (
          <div key={r.x} className="flex items-baseline justify-between gap-3 border-b border-line/70 py-2">
            <span className={`num text-[13px] ${r.x === 0 ? "text-ink" : r.x > 0 ? "text-good" : "text-critical"}`}>{fmtX(r.x)}</span>
            <span className="num text-[15px] text-accent">{fmtR(r.risk)}</span>
            <span className="num w-14 text-right text-[12px] text-ink-3">{r.p === null ? "—" : `${(r.p * 100).toFixed(0)}%`}</span>
          </div>
        ))}
      </div>
      <p className="mt-3 text-[11.5px] text-ink-3">Equity against the starting balance · risk on the first trade of the day · chance of passing from there. Simulated for the edge entered; not a forecast.</p>
    </Panel>
  );
}
