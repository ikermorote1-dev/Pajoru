"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Reliability, RiskGauge } from "@/app/copilot/parts";
import { LineChart, SERIES } from "@/components/charts";
import { Button, ErrorState, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";
import type { CalibrationReport, CopilotView } from "@/lib/copilot";
import { usd } from "@/lib/format";
import { Orb } from "./Orb";

type Tape = Array<[number, number]>;
const MONO = "font-mono text-[10px] tracking-[0.14em] uppercase";
const pctS = (p: number, d = 1) => `${(p * 100).toFixed(d)}%`;
const hm = (m: number) => `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
const toneOf = (p: number) => (p < 0.02 ? "text-good" : p < 0.1 ? "text-warning" : "text-critical");

function Box({ title, tag, tagTone = "text-accent", className = "", children }: { title: string; tag?: string; tagTone?: string; className?: string; children: ReactNode }) {
  return (
    <section className={`flex min-w-0 flex-col rounded-md border border-[#1c2a40] bg-[#070d1a]/90 ${className}`}>
      <header className="flex items-center justify-between border-b border-[#1c2a40] px-3 py-1.5">
        <h2 className={`${MONO} text-ink-2`}><span className="mr-1.5 text-accent">●</span>{title}</h2>
        {tag ? <span className={`${MONO} ${tagTone}`}>{tag}</span> : null}
      </header>
      <div className="min-h-0 flex-1 p-3">{children}</div>
    </section>
  );
}

function Counter({ label, value, tone = "text-ink" }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className="px-3">
      <p className={`${MONO} text-ink-3`}>{label}</p>
      <p className={`font-mono text-base font-semibold ${tone}`}>{value}</p>
    </div>
  );
}

function Ticker({ items }: { items: string[] }) {
  const line = items.join("   ·   ");
  return (
    <div className="overflow-hidden whitespace-nowrap border-y border-[#1c2a40] bg-[#0a1220] py-1 font-mono text-[11px] text-ink-2" aria-label="Live ticker">
      <style>{`@keyframes pj-marquee{from{transform:translateX(0)}to{transform:translateX(-50%)}}.pj-marquee{display:inline-block;animation:pj-marquee 60s linear infinite}@media (prefers-reduced-motion: reduce){.pj-marquee{animation:none}}`}</style>
      <span className="pj-marquee"><span className="mr-2 rounded-sm bg-critical/80 px-1.5 text-[10px] font-semibold text-white">LIVE</span>{line}   ·   {line}</span>
    </div>
  );
}

export default function MissionControl() {
  const [key, setKey] = useState("");
  const [live, setLive] = useState(false);
  const [run, setRun] = useState(0); // one query and one risk tape per launch
  const [now, setNow] = useState(() => Date.now());
  const tape = useRef<Tape>([]);
  const root = useRef<HTMLDivElement | null>(null);
  const valid = /^fp_(test|live)_\S+$/.test(key.trim());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const q = useQuery({
    queryKey: ["mission", run, live],
    enabled: live,
    queryFn: async () => {
      const v = await api.post<CopilotView>("/risk/mfp/copilot", { api_key: key.trim() });
      tape.current = [...tape.current, [v.computed_at, v.breach.p] as [number, number]].slice(-720);
      return { v, tape: tape.current };
    },
    refetchInterval: (query) => (query.state.error ? false : 5000),
    retry: false,
  });
  const calib = useQuery({ queryKey: ["copilot-calibration"], queryFn: () => api.get<CalibrationReport>("/risk/copilot/calibration"), retry: false, staleTime: Infinity });
  const v = q.data?.v;
  const c = calib.data?.scores.copilot;
  const clock = new Date(now).toISOString().slice(11, 19);

  const ticker = v ? [
    `BREACH RISK ${pctS(v.breach.p)} BEFORE ${new Date(v.account.reset_at).toISOString().slice(11, 16)} UTC RESET`,
    `ROOM ${usd(v.account.room)} ABOVE ${v.account.binding === "daily_loss" ? "DAILY" : "DRAWDOWN"} FLOOR ${usd(v.account.floor)}`,
    ...v.positions.map((p) => `${p.symbol} ${p.side.toUpperCase()} ${p.size} @ ${p.price} · ${p.stop_status === "crossed" ? "STOP CROSSED, FILLS AT NEXT MARK" : p.stop === null ? "NO STOP" : `STOP HIT ${pctS(p.p_stop ?? 0, 0)}`} · UNREALIZED ${usd(p.unrealized)}`),
    v.stops.equity_if_all_stops_fill !== null ? `IF EVERY STOP FILLS: ${usd(v.stops.equity_if_all_stops_fill)} (${v.stops.stops_keep_you_above_floor ? "ABOVE" : "BELOW"} THE FLOOR)` : `UNPROTECTED: ${v.stops.unprotected.join(", ") || "none"}`,
    `ACCOUNT STREAM ${v.stream.state.toUpperCase()}`,
    c ? `CALIBRATION · ECE ${c.ece.toFixed(3)} · AUC ${c.auc?.toFixed(3)} · SLOPE ${c.calibration_slope.toFixed(2)} · ${calib.data?.situations} OUT-OF-SAMPLE SITUATIONS` : "",
  ].filter(Boolean) : [];

  if (!live || !v) {
    return (
      <div className="mx-auto max-w-xl py-10">
        <p className={`${MONO} text-accent`}>Pajoru // Mission Control</p>
        <h1 className="mt-2 text-2xl font-semibold text-ink">Every live risk number of your account, on one screen</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-2">Breach probability before the reset, simulated equity paths, how your positions move together, the chance each stop is hit, every step of the computation with its timing, account events and the out-of-sample calibration. Read-only: GET requests only; the key stays in server memory while you watch.</p>
        <form className="mt-5 flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (valid) { tape.current = []; setRun((n) => n + 1); setLive(true); } }}>
          <Field label="MyFundedPerps API key"><Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder="fp_test_… or fp_live_…" className="w-80" /></Field>
          <Button type="submit" variant="primary" disabled={!valid || q.isFetching}>{q.isFetching ? "Connecting…" : "Launch"}</Button>
        </form>
        {q.isError ? <div className="mt-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div> : null}
        <p className="mt-6 text-xs text-ink-3">Prefer the guided view? <Link href="/copilot" className="text-accent hover:underline">Risk Copilot →</Link></p>
      </div>
    );
  }

  const fanX = (m: number) => v.computed_at + m * 60_000;
  return (
    <div ref={root} className="-m-2 bg-[#060b16] p-2 text-ink">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#1c2a40] bg-[#070d1a] px-3 py-2">
        <div className="flex items-center gap-3">
          <span className="grid h-8 w-8 place-items-center rounded bg-accent/20 font-mono text-sm font-bold text-accent">PJ</span>
          <div>
            <p className="font-mono text-sm font-semibold tracking-wider text-accent">PAJORU // MISSION CONTROL</p>
            <p className={`${MONO} text-ink-3`}>{v.environment} · {v.account.number} · read-only · GET only</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center divide-x divide-[#1c2a40]">
          <Counter label="Equity" value={usd(v.account.equity)} />
          <Counter label="Room" value={usd(v.account.room)} />
          <Counter label="Breach risk" value={`${v.breach.complete === false ? "≥ " : ""}${pctS(v.breach.p)}`} tone={toneOf(v.breach.p)} />
          <Counter label="Reset in" value={hm(v.account.minutes_to_reset)} />
          <Counter label="Positions" value={v.positions.length} />
          <Counter label="Stream" value={v.stream.state === "live" ? "LIVE" : "REST"} tone={v.stream.state === "live" ? "text-good" : "text-warning"} />
          <Counter label="UTC" value={clock} />
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="ghost" onClick={() => root.current?.requestFullscreen?.()}>Full screen</Button>
          <Button size="sm" variant="ghost" onClick={() => setLive(false)}>Stop</Button>
        </div>
      </div>
      <Ticker items={ticker} />

      <div className="mt-2 grid grid-cols-1 gap-2 xl:grid-cols-12">
        <Box title="Breach risk · before the reset" tag="simulated" tagTone="text-st-simulated" className="xl:col-span-3">
          <div className="flex justify-center"><RiskGauge p={v.breach.p} se={v.breach.se} lowerBound={v.breach.complete === false} label="Breach probability before the reset" /></div>
          <p className={`${MONO} mt-1 text-ink-3`}>Risk tape · this session</p>
          {q.data && q.data.tape.length > 1 ? (
            <LineChart height={90} yFormat={(x) => pctS(x, 0)} yDomain={[0, Math.max(0.05, ...q.data.tape.map((t) => t[1] * 1.2))]} xFormat={(t) => new Date(t).toISOString().slice(11, 16)}
              series={[{ id: "p", label: "Breach risk", points: q.data.tape, color: SERIES[0] }]} />
          ) : <p className="py-6 text-center text-[11px] text-ink-3">collecting a point every 5 s…</p>}
        </Box>
        <Box title="Equity paths · until midnight New York" tag={`${v.breach.n_paths} paths`} className="xl:col-span-5">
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
        <Box title="Risk orb · positions · links · outcomes" tag="calculated + simulated" className="xl:col-span-4">
          <Orb v={v} />
          <p className="mt-1 text-[10.5px] leading-snug text-ink-3">Nodes: positions (area = notional; blue long, orange short; dashed spoke = no stop). Chords: correlation of 1-minute returns. Outer ring: where the {v.breach.n_paths} simulated paths end at the reset (red below the floor); white tick = equity now.</p>
        </Box>

        <Box title="Positions · stops · targets" tag={v.stops.unprotected.length ? `${v.stops.unprotected.length} unprotected` : "all protected"} tagTone={v.stops.unprotected.length ? "text-warning" : "text-good"} className="xl:col-span-5">
          <table className="w-full font-mono text-[11px]">
            <thead><tr className={`${MONO} text-left text-ink-3`}><th className="pb-1">Mkt</th><th>Side</th><th className="text-right">Price</th><th className="text-right">Stop</th><th className="text-right">Target</th><th className="text-right">Unrl.</th><th className="text-right">Risk Δ</th></tr></thead>
            <tbody>
              {v.positions.map((p) => (
                <tr key={p.market_id} className="border-t border-[#1c2a40]">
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
          <p className="mt-2 font-mono text-[11px] text-ink-2">IF EVERY STOP FILLS → <span className={v.stops.stops_keep_you_above_floor ? "text-good" : "text-critical"}>{v.stops.equity_if_all_stops_fill === null ? "undefined (a position has no stop)" : usd(v.stops.equity_if_all_stops_fill)}</span></p>
        </Box>
        <Box title="Stop vs target · first to be hit" tag="simulated" tagTone="text-st-simulated" className="xl:col-span-3">
          <div className="space-y-2">
            {v.positions.map((p) => (
              <div key={p.market_id}>
                <div className="flex justify-between font-mono text-[10.5px]"><span className="text-ink">{p.symbol}</span><span className="text-ink-3">{p.stop_status === "unpriced" ? "no price feed: not simulated" : `stop ${pctS(p.p_stop ?? 0, 0)} · target ${pctS(p.p_take ?? 0, 0)}`}</span></div>
                <div className="mt-0.5 flex h-2 overflow-hidden rounded-sm bg-[#0f1b30]">
                  <div style={{ width: `${(p.p_stop ?? 0) * 100}%` }} className="bg-critical/80" title={`stop hit before the reset in ${pctS(p.p_stop ?? 0)} of paths`} />
                  <div style={{ width: `${(p.p_take ?? 0) * 100}%` }} className="bg-good/80" title={`target hit in ${pctS(p.p_take ?? 0)} of paths`} />
                </div>
              </div>
            ))}
            {v.positions.length === 0 ? <p className="text-[11px] text-ink-3">—</p> : null}
            <p className="pt-1 text-[10px] text-ink-3">Red: stop hit first. Green: target hit first. Gap: still open at the reset.</p>
          </div>
        </Box>
        <Box title="Life of a refresh · step log" tag={`${v.trace.length ? v.trace[v.trace.length - 1].at_ms.toFixed(0) : 0} ms`} className="xl:col-span-4">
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
          <div className="mt-2 border-t border-[#1c2a40] pt-2 font-mono text-[10.5px] text-ink-3">
            {Object.entries(v.data.minute_volatility).map(([m, s]) => <span key={m} className="mr-3">σ1m {m} {(s * 100).toFixed(3)}%</span>)}
            <p>{v.data.history_minutes ?? 0} aligned minutes · prices: {v.data.prices}</p>
          </div>
        </Box>

        <Box title="Do the forecasts hold up · out of sample" tag="calibration" className="xl:col-span-4">
          {c ? <Reliability bins={c.reliability} /> : <p className="text-[11px] text-ink-3">loading…</p>}
        </Box>
        <Box title="Scoreboard · copilot vs baselines" tag={calib.data ? `${calib.data.situations} situations` : ""} className="xl:col-span-4">
          {calib.data ? (
            <table className="w-full font-mono text-[11px]">
              <thead><tr className={`${MONO} text-left text-ink-3`}><th className="pb-1">Model</th><th className="text-right">Brier</th><th className="text-right">ECE</th><th className="text-right">AUC</th><th className="text-right">Slope</th></tr></thead>
              <tbody>
                {Object.entries(calib.data.scores).map(([k, s]) => (
                  <tr key={k} className="border-t border-[#1c2a40]">
                    <td className={`py-1 ${k === "copilot" ? "font-semibold text-accent" : "text-ink-2"}`}>{k.replace(/_/g, " ")}</td>
                    <td className="text-right">{s.brier.toFixed(3)}</td><td className="text-right">{s.ece.toFixed(3)}</td>
                    <td className="text-right">{s.auc?.toFixed(3) ?? "—"}</td><td className="text-right">{s.calibration_slope.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {calib.data ? <p className="mt-2 text-[10.5px] leading-snug text-ink-3">{calib.data.breaches} breaches in {calib.data.situations} random situations on {calib.data.data.symbols.length} Binance perpetuals, {calib.data.data.archives} SHA-256-verified archives; the engine saw only the 3 days before each one.</p> : null}
        </Box>
        <Box title="Account stream · events" tag={v.stream.state} tagTone={v.stream.state === "live" ? "text-good" : "text-warning"} className="xl:col-span-4">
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
      <div className="mt-2"><Ticker items={[
        "MODEL · FILTERED HISTORICAL SIMULATION ON 1-MINUTE RETURNS", "EWMA VOLATILITY · HALF-LIFE 6 H", "STATIONARY BLOCK BOOTSTRAP · MEAN BLOCK 30 MIN",
        "BROWNIAN-BRIDGE CORRECTION FOR TOUCHES INSIDE THE MINUTE", "COMMON RANDOM NUMBERS FOR CONTRIBUTIONS", "STOPS FILL WITH 5 BPS SLIPPAGE · 0.03 % COMMISSION",
        "SIMULATED, NOT A PREDICTION · NOT INVESTMENT ADVICE",
      ]} /></div>
    </div>
  );
}
