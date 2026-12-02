"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { makePacer } from "@/lib/pace";
import { Reliability, RiskGauge } from "@/app/copilot/parts";
import { LineChart, SERIES } from "@/components/charts";
import { Button, ErrorState, Field, Input } from "@/components/ui";
import { useMfpConnection } from "@/lib/mfp";
import { api } from "@/lib/api";
import type { CalibrationReport, CopilotView } from "@/lib/copilot";
import { usd } from "@/lib/format";
import { AccountPanels } from "./AccountPanels";
import { Orb } from "./Orb";

type Tape = Array<[number, number]>;
const LABEL = "text-[11px] text-ink-3";
const pctS = (p: number, d = 1) => `${(p * 100).toFixed(d)}%`;
const hm = (m: number) => `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
const toneOf = (p: number) => (p < 0.02 ? "text-good" : p < 0.1 ? "text-warning" : "text-critical");

function Box({ title, tag, tagTone = "text-accent", className = "", children }: { title: string; tag?: string; tagTone?: string; className?: string; children: ReactNode }) {
  return (
    <section className={`flex min-w-0 flex-col rounded-md border border-line frame ${className}`}>
      <header className="flex items-center justify-between border-b border-line px-3 py-1.5">
        <h2 className="text-xs font-semibold text-ink">{title}</h2>
        {tag ? <span className={`${LABEL} ${tagTone}`}>{tag}</span> : null}
      </header>
      <div className="min-h-0 flex-1 p-3">{children}</div>
    </section>
  );
}

function Counter({ label, value, tone = "text-ink" }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className="px-3">
      <p className={`${LABEL} text-ink-3`}>{label}</p>
      <p className={`num text-base font-medium ${tone}`}>{value}</p>
    </div>
  );
}

const pace = makePacer(5000);

export default function MissionControl() {
  const mfp = useMfpConnection();
  const { key, setKey } = mfp;
  const [started, setLive] = useState(false);
  const [stopped, setStopped] = useState(false);
  // an account already connected (another page, the demo) starts the view at once; Stop pauses it
  const live = started || (mfp.connected && !stopped);
  const [run, setRun] = useState(0); // one query and one risk tape per launch
  const [now, setNow] = useState(() => Date.now());
  const tape = useRef<Tape>([]);
  const root = useRef<HTMLDivElement | null>(null);
  const valid = mfp.ready;
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const q = useQuery({
    queryKey: ["mission", run, live],
    enabled: live,
    queryFn: async () => {
      const v = await pace.time(async () => api.post<CopilotView>("/risk/mfp/copilot", { api_key: await mfp.credential() }));
      tape.current = [...tape.current, [v.computed_at, v.breach.p] as [number, number]].slice(-720);
      return { v, tape: tape.current };
    },
    refetchInterval: (query) => (query.state.error ? false : pace.interval()),
    retry: false,
  });
  const calib = useQuery({ queryKey: ["copilot-calibration"], queryFn: () => api.get<CalibrationReport>("/risk/copilot/calibration"), retry: false, staleTime: Infinity });
  // the risk policy for the next trade, solved on demand from the account's own trades and today's position
  const sizing = useQuery({
    queryKey: ["desk-sizing", run],
    enabled: live && q.isSuccess,
    staleTime: 300_000,
    refetchInterval: 300_000, // the policy moves with equity: re-solve every 5 minutes
    retry: false,
    queryFn: async () => api.post<{ value: Sized }>(
      "/risk/policy", { mfp: { api_key: await mfp.credential() }, win_rate: ASSUMED.win, payoff: ASSUMED.payoff, days: 30, trades_per_day: 3, n_paths: 10_000 }),
  });
  const sized = sizing.data?.value;
  const v = q.data?.v;
  const c = calib.data?.scores.copilot;
  const clock = new Date(now).toISOString().slice(11, 19);


  if (!live || !v) {
    return (
      <div className="mx-auto max-w-xl py-10">
        <h1 className="text-xl font-semibold text-ink">Desk</h1>
        <p className="mt-1 text-sm text-ink-2">Everything about your account&apos;s risk today on one screen, refreshed every 5 seconds. Pajoru only reads the account. The key is sent once and held in the server&apos;s memory; this page keeps only a connection token.</p>
        <form className="mt-5 flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (valid) { setStopped(false); tape.current = []; setRun((n) => n + 1); setLive(true); } }}>
          <Field label="MyFundedPerps API key"><Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder={mfp.placeholder} className="w-80" /></Field>
          <Button type="submit" variant="primary" disabled={!valid || q.isFetching}>{q.isFetching ? "Connecting…" : "Open desk"}</Button>
        </form>
        {q.isError ? <div className="mt-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div> : null}
        <p className="mt-6 text-xs text-ink-3">For a step-by-step view and order testing, see <Link href="/copilot" className="text-accent hover:underline">Breach risk</Link>.</p>
      </div>
    );
  }

  const fanX = (m: number) => v.computed_at + m * 60_000;
  return (
    <div ref={root} className="-m-2 bg-bg p-2 text-ink">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-surface px-3 py-2">
        <div className="flex items-center gap-3">
          <div>
            <h1 className="text-base font-semibold text-ink">Desk</h1>
            <p className={LABEL}>{v.environment === "sandbox" ? "Sandbox" : "Live"} account {v.account.number}, read-only</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center divide-x divide-line">
          <Counter label="Equity" value={usd(v.account.equity)} />
          <Counter label="Room" value={usd(v.account.room)} />
          <Counter label="Breach risk" value={`${v.breach.complete === false ? "≥ " : ""}${pctS(v.breach.p)}`} tone={toneOf(v.breach.p)} />
          <Counter label="Reset in" value={hm(v.account.minutes_to_reset)} />
          <Counter label="Positions" value={v.positions.length} />
          <Counter label="Updates" value={v.stream.state === "live" ? "stream" : "every 20 s"} tone={v.stream.state === "live" ? "text-good" : "text-warning"} />
          <Counter label="UTC" value={clock} />
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="ghost" disabled={sizing.isFetching} onClick={() => sizing.refetch()} title="Solve the risk policy for this account now">{sizing.isFetching ? "Sizing…" : sized ? "Re-size" : "Size next trade"}</Button>
          <Button size="sm" variant="ghost" onClick={() => root.current?.requestFullscreen?.()}>Full screen</Button>
          <Button size="sm" variant="ghost" onClick={() => { setLive(false); setStopped(true); }}>Stop</Button>
        </div>
      </div>

      {v.rate_warning ? <p className="mt-2 rounded-md border border-warning/50 px-3 py-1.5 text-xs text-warning">MyFundedPerps warns this key is near its request limit: {v.rate_warning.warning}</p> : null}
      <TodayStrip v={v} sized={sized} sizing={sizing.isFetching} />
      <div className="mt-1.5 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-[11.5px] text-ink-3">
        <LossBudget v={v} sized={sized} />
        <Link href="/trade-replay" className="hover:text-accent">What would these sizes have done to your past trades? Trade replay →</Link>
      </div>
      <OrderGate markets={v.markets ?? []} credential={mfp.credential} />
      <div className="mt-2 grid grid-cols-1 gap-2 xl:grid-cols-12">
        <Box title="Chance of hitting the limit today" tag="simulated" tagTone="text-st-simulated" className="xl:col-span-3">
          <div className="flex justify-center"><RiskGauge p={v.breach.p} se={v.breach.se} lowerBound={v.breach.complete === false} label="Breach probability before the reset" /></div>
          <p className={`${LABEL} mt-1 text-ink-3`}>This session</p>
          {q.data && q.data.tape.length > 1 ? (
            <LineChart height={90} yFormat={(x) => pctS(x, 0)} yDomain={[0, Math.max(0.05, ...q.data.tape.map((t) => t[1] * 1.2))]} xFormat={(t) => new Date(t).toISOString().slice(11, 16)}
              series={[{ id: "p", label: "Breach risk", points: q.data.tape, color: SERIES[0] }]} />
          ) : <p className="py-6 text-center text-[11px] text-ink-3">collecting a point every 5 s…</p>}
        </Box>
        <Box title="Equity until midnight New York" tag={`${v.breach.n_paths} paths`} className="xl:col-span-5">
          <LineChart height={300} yFormat={(x) => usd(x)} xFormat={(t) => new Date(t).toISOString().slice(11, 16)}
            bands={[
              { id: "o", label: "5–95 %", lo: v.breach.fan.map((r) => [fanX(r[0]), r[1]]), hi: v.breach.fan.map((r) => [fanX(r[0]), r[5]]), color: SERIES[0], opacity: 0.16 },
              { id: "i", label: "25–75 %", lo: v.breach.fan.map((r) => [fanX(r[0]), r[2]]), hi: v.breach.fan.map((r) => [fanX(r[0]), r[4]]), color: SERIES[0], opacity: 0.34 },
            ]}
            series={[
              { id: "m", label: "Median", points: v.breach.fan.map((r) => [fanX(r[0]), r[3]]), color: SERIES[0] },
              { id: "f", label: "Floor", points: [[v.computed_at, v.account.floor], [fanX(v.account.minutes_to_reset), v.account.floor]], color: "#eb6263", dashed: true },
            ]} />
          <div className="mt-2 grid grid-cols-3 gap-2 font-mono text-[11px]">
            <p><span className="text-ink-3">P5 AT RESET </span>{v.breach.end_equity ? usd(v.breach.end_equity.q05) : "—"}</p>
            <p><span className="text-ink-3">MEDIAN </span>{v.breach.end_equity ? usd(v.breach.end_equity.median) : "—"}</p>
            <p><span className="text-ink-3">P95 </span>{v.breach.end_equity ? usd(v.breach.end_equity.q95) : "—"}</p>
          </div>
        </Box>
        <Box title="Positions and where the day can end" tag="" className="xl:col-span-4">
          <Orb v={v} />
          <p className="mt-1 text-[10.5px] leading-snug text-ink-3">Nodes: positions (area = notional; blue long, orange short; dashed spoke = no stop). Chords: correlation of 1-minute returns. Outer ring: where the {v.breach.n_paths} simulated paths end at the reset (red below the floor); white tick = equity now.</p>
        </Box>

        <Box title="Positions" tag={v.stops.unprotected.length ? `${v.stops.unprotected.length} unprotected` : "all protected"} tagTone={v.stops.unprotected.length ? "text-warning" : "text-good"} className="xl:col-span-5">
          <table className="w-full font-mono text-[11px]">
            <thead><tr className={`${LABEL} text-left text-ink-3`}><th className="pb-1">Mkt</th><th>Side</th><th className="text-right">Price</th><th className="text-right">Stop</th><th className="text-right">Target</th><th className="text-right">Unrl.</th><th className="text-right">Risk Δ</th></tr></thead>
            <tbody>
              {v.positions.map((p) => (
                <tr key={p.market_id} className="border-t border-line">
                  <td className="py-1 font-semibold text-ink">{p.symbol}</td>
                  <td className={p.side === "long" ? "text-[#338ced]" : "text-[#e76624]"}>{p.side}</td>
                  <td className="text-right">{p.price}</td>
                  <td className="text-right">{p.stop_status === "unpriced" ? <span className="text-warning" title="no public price feed: not simulated">no feed</span> : p.stop === null ? <span className="text-warning">none</span> : p.stop_status === "crossed" ? <span className="text-warning" title="the price is through this stop; it fills at the next mark">{p.stop.toPrecision(6)} ✕</span> : p.stop.toPrecision(6)}</td>
                  <td className="text-right">{p.take === null ? "—" : p.take.toPrecision(6)}</td>
                  <td className={`text-right ${p.unrealized >= 0 ? "text-good" : "text-critical"}`}>{usd(p.unrealized)}</td>
                  <td className="text-right">{p.contribution === null || p.contribution === undefined ? "—" : `${(p.contribution * 100).toFixed(1)}pt`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {v.positions.length === 0 ? <p className="py-4 text-center text-[11px] text-ink-3">no open positions</p> : null}
          {v.positions.length === 0 ? null : <p className="mt-2 font-mono text-[11px] text-ink-2">IF EVERY STOP FILLS → <span className={v.stops.stops_keep_you_above_floor ? "text-good" : "text-critical"}>{v.stops.equity_if_all_stops_fill === null ? "undefined (a position has no stop)" : usd(v.stops.equity_if_all_stops_fill)}</span></p>}
        </Box>
        <Box title="Stop or target first?" tag="simulated" tagTone="text-st-simulated" className="xl:col-span-3">
          <div className="space-y-2">
            {v.positions.map((p) => (
              <div key={p.market_id}>
                <div className="flex justify-between font-mono text-[10.5px]"><span className="text-ink">{p.symbol}</span><span className="text-ink-3">{p.stop_status === "unpriced" ? "no price feed: not simulated" : `stop ${pctS(p.p_stop ?? 0, 0)} · target ${pctS(p.p_take ?? 0, 0)}`}</span></div>
                <div className="mt-0.5 flex h-2 overflow-hidden rounded-sm bg-surface-2">
                  <div style={{ width: `${(p.p_stop ?? 0) * 100}%` }} className="bg-critical/80" title={`stop hit before the reset in ${pctS(p.p_stop ?? 0)} of paths`} />
                  <div style={{ width: `${(p.p_take ?? 0) * 100}%` }} className="bg-good/80" title={`target hit in ${pctS(p.p_take ?? 0)} of paths`} />
                </div>
              </div>
            ))}
            {v.positions.length === 0 ? <p className="text-[11px] text-ink-3">—</p> : null}
            <p className="pt-1 text-[10px] text-ink-3">Red: stop hit first. Green: target hit first. Gap: still open at the reset.</p>
          </div>
        </Box>
        <Box title="Last refresh" tag={`${v.trace.length ? v.trace[v.trace.length - 1].at_ms.toFixed(0) : 0} ms`} className="xl:col-span-4">
          <ol className="space-y-0.5 font-mono text-[10.5px]">
            {v.trace.map((t) => (
              <li key={t.step} className="grid grid-cols-[3.2rem_5.6rem_1fr_3.6rem] gap-1">
                <span className="text-ink-3">{(t.at_ms / 1000).toFixed(3)}</span>
                <span className="text-accent">{t.step}</span>
                <span className="truncate text-ink-2" title={t.detail}>{t.detail}</span>
                <span className="text-right text-ink-3">{t.ms.toFixed(0)} ms</span>
              </li>
            ))}
          </ol>
          <div className="mt-2 border-t border-line pt-2 font-mono text-[10.5px] text-ink-3">
            {Object.entries(v.data.minute_volatility).map(([m, s]) => <span key={m} className="mr-3">σ1m {m} {(s * 100).toFixed(3)}%</span>)}
            <p>{v.data.history_minutes ?? 0} aligned minutes · prices: {v.data.prices}</p>
          </div>
        </Box>

        <Box title="Calibration" className="xl:col-span-4">
          {c ? <Reliability bins={c.reliability} /> : <p className="text-[11px] text-ink-3">loading…</p>}
        </Box>
        <Box title="Compared with simpler models" tag={calib.data ? `${calib.data.situations} situations` : ""} className="xl:col-span-4">
          {calib.data ? (
            <table className="w-full font-mono text-[11px]">
              <thead><tr className={`${LABEL} text-left text-ink-3`}><th className="pb-1">Model</th><th className="text-right">Brier</th><th className="text-right">ECE</th><th className="text-right">AUC</th><th className="text-right">Slope</th></tr></thead>
              <tbody>
                {Object.entries(calib.data.scores).map(([k, s]) => (
                  <tr key={k} className="border-t border-line">
                    <td className={`py-1 ${k === "copilot" ? "font-semibold text-accent" : "text-ink-2"}`}>{k === "copilot" ? "this model" : k.replace(/_/g, " ")}</td>
                    <td className="text-right">{s.brier.toFixed(3)}</td><td className="text-right">{s.ece.toFixed(3)}</td>
                    <td className="text-right">{s.auc?.toFixed(3) ?? "—"}</td><td className="text-right">{s.calibration_slope.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {calib.data ? <p className="mt-2 text-[10.5px] leading-snug text-ink-3">{calib.data.breaches} breaches in {calib.data.situations} random situations on {calib.data.data.symbols.length} Binance perpetuals, {calib.data.data.archives} SHA-256-verified archives; the engine saw only the 3 days before each one.</p> : null}
        </Box>
        <Box title="Account events" tag={v.stream.state} tagTone={v.stream.state === "live" ? "text-good" : "text-warning"} className="xl:col-span-4">
          {v.stream.events.length ? (
            <ol className="space-y-0.5 font-mono text-[10.5px]">
              {[...v.stream.events].reverse().slice(0, 10).map((e, i) => (
                <li key={i} className="grid grid-cols-[4.2rem_6rem_1fr] gap-1">
                  <span className="text-ink-3">{e.time ? new Date(e.time).toISOString().slice(11, 19) : "—"}</span>
                  <span className="text-accent">{e.type} {e.event ?? ""}</span>
                  <span className="truncate text-ink-2">{[e.symbol, e.side, e.size, e.price, e.reason].filter((x) => x !== null && x !== undefined).join(" · ")}</span>
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-[11px] leading-relaxed text-ink-3">{v.stream.state === "live" ? "Connected; no events yet." : `No live stream here${v.stream.reason ? `: ${v.stream.reason}` : ""}. Positions and orders are re-read through the REST API every 20 s.`}</p>
          )}
          {v.notes.length ? <p className="mt-2 text-[10.5px] text-warning">{v.notes.join(" · ")}</p> : null}
        </Box>
      </div>
      <AccountPanels credential={mfp.credential} run={run} />
      <p className="mt-2 text-[11px] text-ink-3">Simulated from the last three days of 1-minute prices, with stops and fees. A simulation, not a prediction.</p>
    </div>
  );
}

interface Sized {
  now: { state: string; risk: number | null; risk_usd?: number; p_pass_mc?: number } | null;
  expectancy_after_costs_r: number;
  account?: { trades: number; uses_own_trades: boolean; own_trades_unusable?: string; assumed_trades?: number; own_expectancy_r?: number };
}

/** Until the account has 20 closed trades the policy uses this edge; the strip says so next to the number. */
const ASSUMED = { win: 0.42, payoff: 1.8 };

/** The four numbers a trader needs before the next trade, in plain words. */
function TodayStrip({ v, sized, sizing }: {
  v: CopilotView;
  sized: Sized | undefined;
  sizing: boolean;
}) {
  const acc = sized?.account;
  const own = acc?.uses_own_trades;
  const edgeFrom = !acc ? "" : own ? `your ${acc.trades} trades`
    : acc.assumed_trades ? `your ${acc.trades} trades + ${acc.assumed_trades} assumed (${pctS(ASSUMED.win, 0)} wins, payoff ${ASSUMED.payoff})`
    : acc.own_trades_unusable ? `assumed ${pctS(ASSUMED.win, 0)} wins, payoff ${ASSUMED.payoff}: own trades unusable (${acc.own_trades_unusable})`
    : `assumed ${pctS(ASSUMED.win, 0)} wins, payoff ${ASSUMED.payoff}: no closed trades yet`;
  // a losing edge makes bold bets the only route to the target: say stop instead of recommending them
  const losing = sized !== undefined && sized.expectancy_after_costs_r <= 0;
  const active = sized?.now?.state === "active" && sized.now.risk !== null;
  const nextTrade = !sized ? (sizing ? "solving…" : "—")
    : losing ? "stop: losing edge"
    : !active ? "—"
    : sized.now!.risk === 0 ? "skip it" : `${pctS(sized.now!.risk!, 2)} · ${usd(sized.now!.risk_usd)}`;
  const riskHint = !sized ? "risk policy for your rules and today's result"
    : losing ? `${edgeFrom} lose ${Math.abs(sized.expectancy_after_costs_r).toFixed(2)} R a trade after costs; only ${active ? pctS(sized.now!.risk!, 1) : "maximum"} bets could still pass. Fix the edge first.`
    : `risk policy from ${edgeFrom} and today's result`;
  const pass = sized?.now?.p_pass_mc !== undefined ? pctS(sized.now.p_pass_mc) : "—";
  const cells: Array<{ label: string; value: string; hint: string; tone: string; meter?: number }> = [
    { label: "Room left today", value: usd(v.account.room), hint: `you can still lose this before the ${v.account.binding === "daily_loss" ? "daily loss limit" : "drawdown floor"} at ${usd(v.account.floor)}`, tone: v.account.room > 0 ? "text-ink" : "text-critical" },
    { label: "Breach before reset", value: `${v.breach.complete === false ? "≥ " : ""}${pctS(v.breach.p)}`, hint: `chance of touching that limit in the ${hm(v.account.minutes_to_reset)} to the reset, simulated from your positions and stops`, tone: toneOf(v.breach.p), meter: v.breach.p },
    { label: "Next trade risk", value: nextTrade, hint: riskHint, tone: losing ? "text-critical" : "text-accent" },
    { label: "Chance of passing", value: pass, hint: losing ? "even with those bets, simulated over 30 days" : "from here, following that policy, simulated over 30 days, up to 3 trades a day", tone: losing ? "text-critical" : "text-good", meter: sized?.now?.p_pass_mc },
  ];
  return (
    <div className="mt-2 grid grid-cols-2 gap-2 xl:grid-cols-4">
      {cells.map((c, i) => (
        <div key={c.label} className={`frame flex flex-col rounded-[var(--radius-panel)] border px-4 pb-3 pt-3 ${i === 2 ? "frame-accent border-accent/30" : "border-line"}`}>
          <p className="label">{c.label}</p>
          <p className={`num mt-2 text-[30px] font-medium leading-none ${c.tone} ${c.value.length > 16 ? "!text-lg !leading-[30px]" : ""}`}>{c.value}</p>
          <div className={`meter mt-3 ${c.tone}`} aria-hidden style={{ visibility: c.meter === undefined ? "hidden" : "visible" }}><i style={{ ["--v" as string]: Math.min(1, Math.max(0.01, c.meter ?? 0)) }} /></div>
          <p className="mt-2 text-[11.5px] leading-snug text-ink-3">{c.hint}</p>
        </div>
      ))}
    </div>
  );
}

/** How many full losses at the recommended size fit before each floor: the day's loss budget in trades. */
function LossBudget({ v, sized }: { v: CopilotView; sized: Sized | undefined }) {
  const risk = sized?.now?.state === "active" && sized.now.risk && sized.expectancy_after_costs_r > 0 ? sized.now.risk_usd : undefined;
  if (!risk) return <span />;
  const daily = v.account.daily_floor !== null ? Math.floor((v.account.equity - v.account.daily_floor) / risk) : null;
  const dd = v.account.drawdown_floor !== null ? Math.floor((v.account.equity - v.account.drawdown_floor) / risk) : null;
  return (
    <span>
      <span className="label mr-2">Loss budget</span>
      at {usd(risk)} a trade: <span className="num text-ink">{daily ?? "—"}</span> full losses before the daily limit
      {dd !== null ? <>, <span className="num text-ink">{dd}</span> before the drawdown floor</> : null}
    </span>
  );
}

interface GateCheck { id: string; label: string; status: "pass" | "fail" | "resize"; detail: string }
interface GateOut {
  gate: { decision: "GO" | "RESIZE" | "BLOCK"; size: number; suggested_size: number | null; loss_at_suggested: number | null; headline: string; checks: GateCheck[] };
  order: { market_id: string; side: string; price: number; stop: number | null };
  breach: { limit: number; p_without: number; p_with_order: number | null; max_size: number | null };
}
const DECISION: Record<string, { cls: string; frame: string; text: string }> = {
  GO: { cls: "text-good", frame: "border-good/40", text: "send it as it is" },
  RESIZE: { cls: "text-accent", frame: "border-accent/50", text: "place a smaller size" },
  BLOCK: { cls: "text-critical", frame: "border-critical/50", text: "do not place this order" },
};
const MARK: Record<string, [string, string]> = { pass: ["✓", "text-good"], fail: ["✕", "text-critical"], resize: ["↓", "text-accent"] };

/** One verdict for an order before it is sent: the same check bots and AI agents call (API and MCP). */
function OrderGate({ markets, credential }: { markets: Array<{ market_id: string; symbol: string | null }>; credential: () => Promise<string> }) {
  const [market, setMarket] = useState("binance|BTCUSDT");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [size, setSize] = useState("0.05");
  const [stopPct, setStopPct] = useState("1.5");
  const [limit, setLimit] = useState("5");
  const [limitsOnly, setLimitsOnly] = useState(false);
  const check = useMutation({
    mutationFn: async () => api.post<GateOut>("/risk/gate", {
      api_key: await credential(), mode: limitsOnly ? "limits" : "full", breach_limit: Number(limit) / 100,
      order: { market_id: market, side, size: Number(size), ...(stopPct ? { stop_pct: Number(stopPct) } : {}) },
    }),
  });
  const g = check.data?.gate;
  const d = g ? DECISION[g.decision] : null;
  const options = markets.length ? markets : [{ market_id: "binance|BTCUSDT", symbol: "BTC" }];
  const field = "h-8 rounded-[3px] border border-line-strong bg-bg/60 px-2 text-[13px] text-ink outline-none focus:border-accent";
  return (
    <section className="frame mt-2 rounded-[var(--radius-panel)] border border-line px-4 py-3" aria-label="Pre-trade gate">
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <div className="mr-2 min-w-[180px]">
          <p className="label">Pre-trade gate</p>
          <p className="mt-0.5 text-[12px] text-ink-3">GO, RESIZE or BLOCK before you send it</p>
        </div>
        <label className="flex flex-col gap-1"><span className="label">Market</span>
          <select className={`${field} w-40`} value={market} onChange={(e) => setMarket(e.target.value)}>
            {options.map((m) => <option key={m.market_id} value={m.market_id}>{m.symbol ?? m.market_id}</option>)}
          </select></label>
        <div className="flex flex-col gap-1"><span className="label">Side</span>
          <div className="flex rounded-[3px] border border-line-strong p-0.5" role="group" aria-label="Side">
            {(["buy", "sell"] as const).map((s) => (
              <button key={s} type="button" aria-pressed={side === s} onClick={() => setSide(s)}
                className={`rounded-[2px] px-3 py-1 text-[12px] ${side === s ? (s === "buy" ? "bg-good/15 text-good" : "bg-critical/15 text-critical") : "text-ink-3 hover:text-ink"}`}>{s}</button>
            ))}
          </div></div>
        <label className="flex flex-col gap-1"><span className="label">Size</span><input className={`${field} w-24`} type="number" min={0} step="any" value={size} onChange={(e) => setSize(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="label">Stop, % away</span><input className={`${field} w-24`} type="number" min={0} step="any" value={stopPct} onChange={(e) => setStopPct(e.target.value)} placeholder="none" /></label>
        <label className="flex flex-col gap-1"><span className="label">Breach limit %</span><input className={`${field} w-20`} type="number" min={1} max={50} value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
        <label className="mb-1.5 flex items-center gap-1.5 text-[12px] text-ink-2"><input type="checkbox" checked={limitsOnly} onChange={(e) => setLimitsOnly(e.target.checked)} />limits only</label>
        <Button size="sm" variant="primary" disabled={check.isPending || !(Number(size) > 0)} onClick={() => check.mutate()}>{check.isPending ? "Checking…" : "Check order"}</Button>
        <a href="https://github.com/ikermorote1-dev/Pajoru/blob/HEAD/README.md#pre-trade-gate" target="_blank" rel="noopener noreferrer" className="mb-1.5 ml-auto text-[11.5px] text-ink-3 hover:text-accent">Same check for bots and AI agents (API, MCP) →</a>
      </div>
      {check.isError ? <div className="mt-3"><ErrorState error={check.error} /></div> : null}
      {g && d ? (
        <div className={`mt-3 grid gap-3 rounded-[3px] border ${d.frame} bg-bg/40 p-3 md:grid-cols-[220px_1fr]`}>
          <div>
            <p className={`num text-[34px] font-semibold leading-none tracking-[-0.02em] ${d.cls}`}>{g.decision}</p>
            <p className="mt-1 text-[12px] text-ink-3">{d.text}</p>
            {g.decision === "RESIZE" && g.suggested_size !== null ? <p className="mt-2 text-[13px] text-ink">size <span className="num text-accent">{g.suggested_size}</span>{g.loss_at_suggested !== null ? <span className="text-ink-3"> · {usd(g.loss_at_suggested)} at the stop</span> : null}</p> : null}
          </div>
          <div>
            <p className="text-[13px] leading-relaxed text-ink">{g.headline}</p>
            <ul className="mt-2 grid gap-x-6 gap-y-1 lg:grid-cols-2">
              {g.checks.map((c) => (
                <li key={c.id} className="flex gap-2 text-[12px] leading-snug text-ink-2">
                  <span className={`num w-3 shrink-0 ${MARK[c.status][1]}`} aria-label={c.status}>{MARK[c.status][0]}</span>
                  <span><span className="text-ink">{c.label}.</span> {c.detail}</span>
                </li>
              ))}
            </ul>
            <p className="mt-2 text-[11px] text-st-simulated">Simulated check of the order against your limits and the policy; not a forecast of the trade.</p>
          </div>
        </div>
      ) : null}
    </section>
  );
}
