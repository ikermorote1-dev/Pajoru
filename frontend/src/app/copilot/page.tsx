"use client";

import { makePacer } from "@/lib/pace";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { LineChart, SERIES } from "@/components/charts";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Select, Skeleton, Stat, StatusBadge, StatusPill, Table } from "@/components/ui";
import { useMfpConnection } from "@/lib/mfp";
import { api } from "@/lib/api";
import { date, num, pct, usd } from "@/lib/format";
import { Reliability, type ReliabilityBin, RiskGauge, riskTone } from "./parts";

interface Row {
  market_id: string; symbol: string; feed: string | null; side: string; size: number; entry: number; price: number; unrealized: number;
  stop: number | null; stop_status?: "working" | "crossed" | "none" | "unpriced"; take: number | null; loss_at_stop: number | null; p_stop?: number | null; p_take?: number | null; contribution?: number | null;
}
interface StreamEvent { type: string; event: string | null; time: number | null; symbol: string | null; side: string | null; size: number | null; price: number | null; reason: string | null }
interface View {
  environment: "sandbox" | "live";
  rate_warning?: { warning: string; seconds_ago: number } | null;
  account: { number: string; equity: number; equity_snapshot: number; equity_status: "observed" | "estimated"; equity_snapshot_age_s: number; daily_floor: number | null; drawdown_floor: number | null; floor: number; binding: "daily_loss" | "drawdown"; room: number; minutes_to_reset: number; reset_at: number };
  breach: { p: number; complete?: boolean; se: number; median_minutes_to_breach: number | null; end_equity: { q05: number; median: number; q95: number } | null; fan: number[][]; n_paths: number };
  stops: { unprotected: string[]; equity_if_all_stops_fill: number | null; stops_keep_you_above_floor: boolean | null };
  positions: Row[];
  what_if: WhatIf | null;
  markets: Array<{ market_id: string; symbol: string }>;
  stream: { state: string; reason: string | null; events: StreamEvent[]; seconds_since_frame?: number | null };
  notes: string[]; computed_at: number;
}
interface WhatIf { market_id: string; side: string; price: number; stop: number | null; target: number; p_without: number; max_size: number; max_notional: number; p_at_max_size: number; size?: number; p_with_order?: number; loss_at_stop?: number | null; note: string | null }
interface Calibration {
  situations: number; breaches: number; data: { symbols: string[]; first_minute: number; last_minute: number; archives: number; all_checksums_verified: boolean };
  scores: Record<string, { brier: number; brier_skill: number | null; ece: number; auc: number | null; calibration_slope: number; calibration_intercept: number; log_loss: number; reliability: ReliabilityBin[] }>;
}

const hm = (minutes: number) => `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
const pp = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)} pts`);
const VARIANT_LABEL: Record<string, string> = {
  copilot: "This model", gaussian_constant_vol: "Gaussian, constant volatility", no_in_minute_correction: "Without the in-minute correction", stop_rule: "Rule: loss at stops vs room",
};

function beep() {
  try {
    const ctx = new AudioContext();
    const o = ctx.createOscillator();
    o.frequency.value = 880;
    o.connect(ctx.destination);
    o.start();
    o.stop(ctx.currentTime + 0.25);
  } catch { /* audio not available */ }
}

const pace = makePacer(5000);

export default function RiskCopilot() {
  const mfp = useMfpConnection();
  const { key, setKey } = mfp;
  const [started, setLive] = useState(false);
  const [stopped, setStopped] = useState(false);
  // an account already connected (another page, the demo) starts the view at once; Stop pauses it
  const live = started || (mfp.connected && !stopped);
  const [run, setRun] = useState(0); // one query per start, so a new key never shows the last account's view
  const [alertAt, setAlertAt] = useState(10);
  const [notify, setNotify] = useState(false);
  const valid = mfp.ready;
  const q = useQuery({
    queryKey: ["copilot", run, live],
    enabled: live,
    queryFn: async () => pace.time(async () => api.post<View>("/risk/mfp/copilot", { api_key: await mfp.credential() })),
    refetchInterval: (query) => (query.state.error ? false : pace.interval()),
    retry: false,
  });
  const calib = useQuery({ queryKey: ["copilot-calibration"], queryFn: () => api.get<Calibration>("/risk/copilot/calibration"), retry: false, staleTime: Infinity });
  const v = q.data;
  const last = useRef<number | null>(null);
  useEffect(() => {
    if (!v) return;
    const p = v.breach.p;
    document.title = `${(p * 100).toFixed(1)} % breach risk · Pajoru`;
    const prev = last.current;
    last.current = p;
    if (prev !== null && prev < alertAt / 100 && p >= alertAt / 100) {
      beep();
      if (notify && typeof Notification !== "undefined" && Notification.permission === "granted") {
        new Notification("Pajoru breach risk", { body: `Breach risk before the reset is now ${(p * 100).toFixed(1)} % (alert at ${alertAt} %).` });
      }
    }
  }, [v, alertAt, notify]);
  useEffect(() => () => { document.title = "Pajoru"; }, []);

  return (
    <div>
      <PageHeader title="Breach risk"
        lede="The chance your account hits its loss limit before the reset at midnight New York, from your open positions and stops." />

      {!live ? (
        <Panel className="mb-4" title="Connect the account" subtitle="Read-only: GET requests only. The key is sent once and held in the server's memory, never on disk or in logs; this page keeps only a connection token that expires after an hour unused.">
          <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (valid) { setStopped(false); setRun((n) => n + 1); last.current = null; setLive(true); } }}>
            <Field label="API key" hint="Read Only is enough; fp_test_ keys reach sandbox accounts">
              <Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder={mfp.placeholder} className="w-80" />
            </Field>
            <Button type="submit" variant="primary" disabled={!valid}>Start</Button>
          </form>
        </Panel>
      ) : null}

      {q.isError ? <div className="mb-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div> : null}
      {live && q.isLoading ? <Skeleton h={360} /> : null}
      {!live ? <EmptyState title="Connect an account to start" detail="The copilot needs your open positions and working stops; it never places or changes orders." /> : null}

      {v?.rate_warning ? <div className="mb-3"><Notice tone="warning">MyFundedPerps warns that this key is near its request limit: {v.rate_warning.warning}</Notice></div> : null}
      {v ? (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-ink-2">
            <StatusPill tone={v.stream.state === "live" ? "good" : "neutral"}>{v.stream.state === "live" ? "account stream live" : `account stream ${v.stream.state}`}</StatusPill>
            <span>{v.environment === "sandbox" ? "Sandbox account" : "Live account"} {v.account.number} · updated {date(v.computed_at, true)} · refresh every 5 s</span>
            {v.stream.state !== "live" && v.stream.reason ? <span className="text-ink-3">({v.stream.reason}; positions and orders are re-read every 20 s)</span> : null}
            <Button size="sm" variant="ghost" onClick={() => { setLive(false); setStopped(true); }}>Stop</Button>
          </div>
          <Grid cols={2} className="mb-4">
            <Panel title={`Chance of touching the ${v.account.binding === "daily_loss" ? "daily-loss" : "drawdown"} floor before the reset`} subtitle={`Resets in ${hm(v.account.minutes_to_reset)} (midnight New York) · ${num(v.breach.n_paths, 0)} simulated paths`} actions={<StatusBadge status="simulated" />}>
              <div className="flex flex-col items-center">
                <RiskGauge p={v.breach.p} se={v.breach.se} lowerBound={v.breach.complete === false} label="Breach probability before the reset" />
                <p className="mt-1 text-center text-xs text-ink-2">
                  {v.breach.median_minutes_to_breach !== null ? `When it happens, it happens after a median of ${hm(Math.round(v.breach.median_minutes_to_breach))}.` : "No simulated path reached the floor."}
                </p>
              </div>
              <div className="mt-4 flex flex-wrap items-end gap-3">
                <Field label="Alert above %"><Input type="number" min={1} max={99} value={alertAt} onChange={(e) => setAlertAt(Number(e.target.value))} className="w-24" /></Field>
                <Button size="sm" onClick={async () => { if (typeof Notification !== "undefined") setNotify((await Notification.requestPermission()) === "granted"); }}>{notify ? "Desktop alerts on" : "Turn on desktop alerts"}</Button>
                <span className="pb-2 text-[11px] text-ink-3">A sound plays when the risk crosses the threshold.</span>
              </div>
            </Panel>
            <Panel title="Equity paths until the reset" subtitle="5–95 % and 25–75 % of simulated equity; the dashed line is the floor">
              <LineChart height={250} yFormat={(x) => usd(x)}
                bands={[
                  { id: "outer", label: "5–95 %", lo: v.breach.fan.map((r) => [v.computed_at + r[0] * 60_000, r[1]]), hi: v.breach.fan.map((r) => [v.computed_at + r[0] * 60_000, r[5]]), color: SERIES[0], opacity: 0.16 },
                  { id: "inner", label: "25–75 %", lo: v.breach.fan.map((r) => [v.computed_at + r[0] * 60_000, r[2]]), hi: v.breach.fan.map((r) => [v.computed_at + r[0] * 60_000, r[4]]), color: SERIES[0], opacity: 0.34 },
                ]}
                series={[
                  { id: "median", label: "Median", points: v.breach.fan.map((r) => [v.computed_at + r[0] * 60_000, r[3]]), color: SERIES[0] },
                  { id: "floor", label: "Floor", points: v.breach.fan.length ? [[v.computed_at, v.account.floor], [v.computed_at + v.account.minutes_to_reset * 60_000, v.account.floor]] : [], color: "#eb6263", dashed: true },
                ]} xFormat={(t) => new Date(t).toISOString().slice(11, 16)} />
              <Grid cols={3} className="mt-3">
                <Stat label="Equity" status={v.account.equity_status} value={usd(v.account.equity)} hint={v.account.equity_status === "estimated" ? `API snapshot ${usd(v.account.equity_snapshot)}, ${Math.round(v.account.equity_snapshot_age_s)} s ago, moved with live prices` : "from the API"} />
                <Stat label="Room" status="calculated" tone={v.account.room > 0 ? undefined : "critical"} value={usd(v.account.room)} hint={`floor ${usd(v.account.floor)}`} />
                <Stat label="At stops" status="calculated" tone={v.stops.stops_keep_you_above_floor === false ? "critical" : v.stops.stops_keep_you_above_floor ? "good" : "warning"}
                  value={v.stops.equity_if_all_stops_fill === null ? "—" : usd(v.stops.equity_if_all_stops_fill)}
                  hint={v.stops.unprotected.length ? `no stop on ${v.stops.unprotected.join(", ")}` : v.stops.stops_keep_you_above_floor ? "still above the floor" : "below the floor"} />
              </Grid>
            </Panel>
          </Grid>
          {v.stops.unprotected.length ? <div className="mb-4"><Notice tone="warning">{v.stops.unprotected.join(", ")} {v.stops.unprotected.length === 1 ? "has" : "have"} no stop: the loss is limited only by the market.</Notice></div> : null}

          <Panel className="mb-4" title="Open positions" subtitle="Contribution: how much the breach probability falls if that position alone were closed (same random paths)">
            {v.positions.length === 0 ? <p className="text-xs text-ink-3">No open positions: nothing can move the equity before the reset.</p> : (
              <Table dense head={["Market", "Side", "Size", "Price", "Unrealized", "Stop", "Target", "Loss at stop", "Stop hit", "Target hit", "Contribution"]} rows={v.positions.map((r) => [
                r.symbol, r.side, num(r.size, 4), num(r.price, 4), <span key="u" className={r.unrealized >= 0 ? "text-good" : "text-critical"}>{usd(r.unrealized)}</span>,
                r.stop_status === "unpriced" ? <span key="s" className="text-warning">{r.stop === null ? "none" : num(r.stop, 4)} (no price feed: not simulated)</span> : r.stop === null ? <span key="s" className="text-warning">none</span> : r.stop_status === "crossed" ? <span key="s" className="text-warning">{num(r.stop, 4)} (crossed: fills at the next mark)</span> : num(r.stop, 4), r.take === null ? "—" : num(r.take, 4),
                r.loss_at_stop === null ? "—" : usd(r.loss_at_stop), pct(r.p_stop ?? null, 0), pct(r.p_take ?? null, 0), pp(r.contribution),
              ])} />
            )}
          </Panel>

          <WhatIfPanel credential={mfp.credential} markets={v.markets} />

          {v.stream.events.length ? (
            <Panel className="mb-4" title="Account stream events">
              <Table dense head={["Time", "Event", "Market", "Detail"]} rows={[...v.stream.events].reverse().map((e, i) => [
                e.time ? date(e.time, true) : "—", `${e.type} ${e.event ?? ""}`, e.symbol ?? "—", [e.side, e.size, e.price, e.reason].filter((x) => x !== null && x !== undefined).join(" · ") || "—",
              ].map((c, j) => <span key={`${i}-${j}`}>{c}</span>))} />
            </Panel>
          ) : null}
        </>
      ) : null}

      <CalibrationPanel calib={calib.data} error={calib.isError} />
    </div>
  );
}

function WhatIfPanel({ credential, markets }: { credential: () => Promise<string>; markets: Array<{ market_id: string; symbol: string }> }) {
  const [market, setMarket] = useState("binance|BTCUSDT");
  const [side, setSide] = useState("buy");
  const [stopPct, setStopPct] = useState(1);
  const [size, setSize] = useState("");
  const [target, setTarget] = useState(5);
  const run = useMutation({
    mutationFn: async () => api.post<{ what_if: WhatIf }>("/risk/mfp/copilot/what-if", {
      api_key: await credential(), target: target / 100, order: { market_id: market, side, stop_pct: stopPct, ...(size ? { size: Number(size) } : {}) },
    }),
  });
  const w = run.data?.what_if;
  const sym = markets.find((m) => m.market_id === market)?.symbol ?? market;
  return (
    <Panel className="mb-4" title="Test an order before you place it" subtitle="Pajoru adds the order to your open positions and simulates again with the same random paths. It never places orders.">
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); run.mutate(); }}>
        <Field label="Market"><Select value={market} onChange={(e) => setMarket(e.target.value)} className="min-w-40">{(markets.length ? markets : [{ market_id: market, symbol: "BTC" }]).map((m) => <option key={m.market_id} value={m.market_id}>{m.symbol}</option>)}</Select></Field>
        <Field label="Side"><Select value={side} onChange={(e) => setSide(e.target.value)}><option value="buy">Buy (long)</option><option value="sell">Sell (short)</option></Select></Field>
        <Field label="Stop distance %"><Input type="number" min={0.05} max={49} step={0.05} value={stopPct} onChange={(e) => setStopPct(Number(e.target.value))} className="w-28" /></Field>
        <Field label="Size (optional)" hint="base units"><Input type="number" min={0} step="any" value={size} onChange={(e) => setSize(e.target.value)} className="w-32" /></Field>
        <Field label="Keep breach risk under %"><Input type="number" min={0.5} max={50} step={0.5} value={target} onChange={(e) => setTarget(Number(e.target.value))} className="w-28" /></Field>
        <Button type="submit" variant="primary" disabled={run.isPending}>{run.isPending ? "Simulating…" : "Test this order"}</Button>
      </form>
      {run.isError ? <div className="mt-3"><ErrorState error={run.error} /></div> : null}
      {w ? (
        <Grid cols={3} className="mt-4">
          <Stat label={`Largest ${sym} size under ${target} %`} status="simulated" tone="good" value={num(w.max_size, 4)} hint={`${usd(w.max_notional)} notional at ${num(w.price, 4)} · risk with it ${pct(w.p_at_max_size, 1)}${w.note ? ` · ${w.note}` : ""}`} />
          <Stat label="Breach risk now" status="simulated" tone={riskTone(w.p_without)} value={pct(w.p_without, 1)} hint="without the order" />
          {w.p_with_order !== undefined ? (
            <Stat label={`With ${num(w.size ?? 0, 4)} ${sym}`} status="simulated" tone={riskTone(w.p_with_order)} value={pct(w.p_with_order, 1)} hint={w.loss_at_stop ? `loss at the stop ${usd(w.loss_at_stop)}` : undefined} />
          ) : <Stat label="With your size" value="—" hint="enter a size to compare" />}
        </Grid>
      ) : null}
    </Panel>
  );
}

function CalibrationPanel({ calib, error }: { calib?: Calibration; error: boolean }) {
  if (error) return null;
  if (!calib) return <Skeleton h={200} />;
  const c = calib.scores.copilot;
  return (
    <Panel title="Calibration on past data" subtitle={`${num(calib.situations, 0)} random situations on ${calib.data.symbols.length} Binance perpetuals, ${date(calib.data.first_minute)} → ${date(calib.data.last_minute)}, ${calib.data.archives} archives ${calib.data.all_checksums_verified ? "SHA-256-verified" : ""}. The engine saw only the three days before each situation; the outcome is what the next minutes actually did.`}>
      <Grid cols={2}>
        <div>
          <Reliability bins={c.reliability} />
          <p className="mt-2 text-xs text-ink-2">Each dot is a group of forecasts: when the model said x %, the floor was touched y % of the time. Dots on the dashed diagonal are perfectly calibrated; bars are 95 % intervals.</p>
        </div>
        <div>
          <Table dense head={["Forecast", "Brier ↓", "Skill ↑", "ECE ↓", "AUC ↑", "Slope (1 = ideal)"]} rows={Object.entries(calib.scores).map(([k, s]) => [
            <span key="k" className={k === "copilot" ? "font-semibold text-accent-strong" : ""}>{VARIANT_LABEL[k] ?? k}</span>,
            s.brier.toFixed(3), s.brier_skill === null ? "—" : s.brier_skill.toFixed(2), s.ece.toFixed(3), s.auc === null ? "—" : s.auc.toFixed(3), s.calibration_slope.toFixed(2),
          ])} />
          <p className="mt-2 text-xs text-ink-2">{num(calib.breaches, 0)} of {num(calib.situations, 0)} situations touched the floor. Brier: mean squared error of the probability. Skill: improvement over always forecasting the base rate. ECE: average gap between forecast and frequency. AUC: how well breaches rank above non-breaches.</p>
          <p className="mt-1 text-[11px] text-ink-3">Crypto perpetuals only; stocks, metals and FX traded on MyFundedPerps are not in this study.</p>
        </div>
      </Grid>
    </Panel>
  );
}
