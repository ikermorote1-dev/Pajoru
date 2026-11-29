"use client";

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { LineChart } from "@/components/charts";
import { api } from "@/lib/api";
import { usd } from "@/lib/format";

/** Account analytics under the live breach panels: one shared, budget-paced account read a minute. */

interface Desk {
  environment: string;
  account_number: string | null;
  retrieved_at: number;
  fills_read: number;
  rules: { target: number | null; drawdown: number; daily_loss: number | null };
  summary: {
    start: number; equity: number | null; all_time_pnl: number | null; today_pnl: number | null; trades: number; wins: number;
    losses: number; win_rate: number | null; avg_hold_hours: number | null; trades_per_day: number | null; margin_in_use: number | null;
    remaining_profit_equity: number | null;
  };
  fill_grid: { hours: number; start_ms: number; rows: Array<{ market: string; side: string; counts: number[] }>; fills: number; per_hour: number; median_notional: number | null; both_sides_share: number | null };
  recent_fills: Array<{ time: number; symbol: string; side: string; size: number; price: number; notional: number | null; realized_pnl: number | null; fee: number | null; action: string; exit: string | null }>;
  market_rank: Array<{ market: string; trades: number; win_rate: number; mean_r: number | null; t: number | null; net: number }>;
  edge_filter: null | { rows: Array<{ k: number; r: number; level: number; sd: number; innovation: number }>; level: number; sd: number; p_positive: number; obs_sd: number };
  exposure: Array<{ time: number; net: number; long: number; short: number }>;
  pass_path: { available: boolean; reason?: string; days?: number; trades_per_day?: number; points?: Array<{ time: number; equity_rel: number; p_pass: number; policy_risk: number | null }> };
}

const LABEL = "text-[11px] text-ink-3";
const pctS = (p: number | null | undefined, d = 1) => (p === null || p === undefined ? "—" : `${(p * 100).toFixed(d)}%`);
const signed = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v >= 0 ? "+" : "−"}${usd(Math.abs(v))}`);
const hhmm = (ms: number) => new Date(ms).toISOString().slice(11, 16);
const px = (v: number) => (v >= 1000 ? v.toFixed(1) : v >= 1 ? v.toFixed(3) : v.toPrecision(4));

function Box({ title, tag, tagTone = "text-ink-3", className = "", children }: { title: string; tag?: ReactNode; tagTone?: string; className?: string; children: ReactNode }) {
  return (
    <section className={`flex min-w-0 flex-col rounded-md border border-[#2a2c31] bg-[#131416]/90 ${className}`}>
      <header className="flex items-center justify-between gap-2 border-b border-[#2a2c31] px-3 py-1.5">
        <h2 className="text-xs font-semibold text-ink">{title}</h2>
        {tag ? <span className={`${LABEL} ${tagTone}`}>{tag}</span> : null}
      </header>
      <div className="min-h-0 flex-1 p-3">{children}</div>
    </section>
  );
}

export function AccountPanels({ credential, run }: { credential: () => Promise<string>; run: number }) {
  const q = useQuery({
    queryKey: ["desk-analytics", run],
    queryFn: async () => api.post<Desk>("/risk/mfp/desk", { api_key: await credential() }),
    refetchInterval: (query) => (query.state.error ? false : 60_000),
    retry: false,
  });
  if (q.isError) return <p className="mt-2 text-xs text-warning">Account analytics unavailable: {(q.error as Error).message}</p>;
  const d = q.data;
  if (!d) return <p className="mt-2 text-xs text-ink-3">Reading the account&apos;s fills…</p>;
  const s = d.summary;
  return (
    <div className="mt-2 grid grid-cols-1 gap-2 xl:grid-cols-12">
      <Box title="Account" tag={`${d.environment} · ${d.account_number ?? ""}`} className="xl:col-span-3">
        <p className={LABEL}>Since the start</p>
        <p className={`font-mono text-[26px] font-semibold leading-tight ${s.all_time_pnl !== null && s.all_time_pnl >= 0 ? "text-good" : "text-critical"}`}>{signed(s.all_time_pnl)}</p>
        <p className="mt-1 text-xs text-ink-2">Today <span className={`font-mono ${s.today_pnl !== null && s.today_pnl >= 0 ? "text-good" : "text-critical"}`}>{signed(s.today_pnl)}</span>
          {s.remaining_profit_equity !== null ? <> · <span className="font-mono text-ink">{usd(s.remaining_profit_equity)}</span> to the target</> : null}</p>
        <div className="mt-3 grid grid-cols-3 gap-2">
          <div><p className={LABEL}>Trades/day</p><p className="font-mono text-sm text-ink">{s.trades_per_day?.toFixed(1) ?? "—"}</p></div>
          <div><p className={LABEL}>Win rate</p><p className="font-mono text-sm text-ink">{pctS(s.win_rate)}</p></div>
          <div><p className={LABEL}>Avg hold</p><p className="font-mono text-sm text-ink">{s.avg_hold_hours === null ? "—" : `${s.avg_hold_hours.toFixed(1)}h`}</p></div>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px] text-ink-3"><span>Margin in use {pctS(s.margin_in_use, 0)}</span><span>{s.wins}W / {s.losses}L</span></div>
        <div className="mt-1 h-1.5 rounded bg-[#24262b]"><div className="h-1.5 rounded bg-accent" style={{ width: `${Math.min(100, (s.margin_in_use ?? 0) * 100)}%` }} /></div>
      </Box>

      <Box title="Chance of passing, trade by trade" tag={d.pass_path.available ? `risk policy · ${d.pass_path.days} days left` : "needs more trades"} tagTone={d.pass_path.available ? "text-st-simulated" : "text-ink-3"} className="xl:col-span-5">
        {d.pass_path.available && d.pass_path.points?.length ? (
          <>
            <LineChart height={170} zero yFormat={(y) => `${Math.round(y * 100)}%`}
              series={[{ id: "p", label: "Chance of passing", color: "#d4ad62", points: d.pass_path.points.map((p) => [p.time, p.p_pass]) }]} />
            <p className="mt-1 text-[10.5px] text-ink-3">After each closed trade: the risk policy&apos;s chance of passing from that equity with {d.pass_path.days} days left, using the edge of all your trades. It shows where you stood, not what was knowable then.</p>
          </>
        ) : <p className="text-[11px] leading-relaxed text-ink-3">{d.pass_path.reason}. The line appears once the risk policy can be solved from your own trades.</p>}
      </Box>

      <Box title="Fill activity, last 24 h" tag={`${d.fill_grid.fills} fills · ${d.fill_grid.per_hour.toFixed(2)}/h`} className="xl:col-span-4">
        {d.fill_grid.rows.length ? (
          <div className="space-y-[3px]">
            {d.fill_grid.rows.map((r) => {
              const max = Math.max(1, ...d.fill_grid.rows.flatMap((x) => x.counts));
              return (
                <div key={`${r.market}-${r.side}`} className="grid grid-cols-[3.6rem_1fr] items-center gap-2">
                  <span className="truncate font-mono text-[10px] text-ink-3">{r.market} {r.side === "buy" ? "B" : "S"}</span>
                  <div className="grid gap-[2px]" style={{ gridTemplateColumns: `repeat(${d.fill_grid.hours}, minmax(0, 1fr))` }}>
                    {r.counts.map((c, i) => (
                      <span key={i} title={`${r.market} ${r.side}: ${c} fill${c === 1 ? "" : "s"} at ${hhmm(d.fill_grid.start_ms + i * 3_600_000)} UTC`}
                        className="h-3 rounded-[2px]" style={{ background: c ? `rgba(212,173,98,${0.25 + 0.75 * (c / max)})` : "#1c1e22" }} />
                    ))}
                  </div>
                </div>
              );
            })}
            <div className="mt-2 flex justify-between text-[10.5px] text-ink-3">
              <span>median fill {d.fill_grid.median_notional === null ? "—" : usd(d.fill_grid.median_notional)}</span>
              <span>both sides {pctS(d.fill_grid.both_sides_share, 0)}</span>
              <span>{hhmm(d.fill_grid.start_ms)} → now UTC</span>
            </div>
          </div>
        ) : <p className="text-[11px] text-ink-3">No fills in the last 24 hours.</p>}
      </Box>

      <Box title="Markets ranked by your edge" tag="t = mean R ÷ its standard error" className="xl:col-span-5">
        <table className="w-full font-mono text-[11px]">
          <thead><tr className={`${LABEL} text-left`}><th className="pb-1 font-normal">Market</th><th className="text-right font-normal">Trades</th><th className="text-right font-normal">Win</th><th className="text-right font-normal">Mean R</th><th className="text-right font-normal">t</th><th className="text-right font-normal">Net</th></tr></thead>
          <tbody>
            {d.market_rank.slice(0, 8).map((m) => (
              <tr key={m.market} className="border-t border-[#2a2c31]">
                <td className="py-1 text-ink">{m.market}</td><td className="text-right text-ink-2">{m.trades}</td><td className="text-right text-ink-2">{pctS(m.win_rate, 0)}</td>
                <td className={`text-right ${m.mean_r !== null && m.mean_r >= 0 ? "text-good" : "text-critical"}`}>{m.mean_r === null ? "—" : m.mean_r.toFixed(2)}</td>
                <td className="text-right text-ink-2">{m.t === null ? "<5" : m.t.toFixed(2)}</td>
                <td className={`text-right ${m.net >= 0 ? "text-good" : "text-critical"}`}>{signed(m.net)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[10.5px] text-ink-3">Mean R is the average result per trade in units of the risk taken. t above 2 means the market has made you money beyond what luck alone explains; below −2, it has cost you. Markets with fewer than 5 trades get no t yet.</p>
      </Box>

      <Box title="Recent fills" tag={`${d.fills_read} read`} className="xl:col-span-4">
        <ol className="space-y-1.5">
          {d.recent_fills.slice(0, 7).map((f, i) => {
            const tone = f.exit === "stop_loss" ? "border-critical/60 text-critical" : f.exit === "take_profit" ? "border-good/60 text-good" : f.action === "open" || f.action === "add" ? "border-accent/60 text-accent" : "border-line-strong text-ink-2";
            return (
              <li key={`${f.time}-${i}`} className="grid grid-cols-[3.8rem_1fr_auto] items-center gap-2 text-[11px]">
                <span className={`rounded border px-1 text-center font-mono text-[10px] uppercase ${tone}`}>{f.exit === "stop_loss" ? "stop" : f.exit === "take_profit" ? "target" : f.action}</span>
                <span className="truncate text-ink-2"><span className="text-ink">{f.symbol}</span> {f.side} {f.size} @ {px(Number(f.price))} <span className="text-ink-3">{hhmm(f.time)}</span></span>
                <span className={`font-mono ${f.realized_pnl ? (f.realized_pnl >= 0 ? "text-good" : "text-critical") : "text-ink-3"}`}>{f.realized_pnl ? signed(f.realized_pnl) : ""}</span>
              </li>
            );
          })}
        </ol>
      </Box>

      <Box title="Is the edge changing?" tag={d.edge_filter ? `P(edge > 0) ${pctS(d.edge_filter.p_positive, 0)}` : "needs 5 trades"} tagTone="text-st-estimated" className="xl:col-span-3">
        {d.edge_filter ? (
          <>
            <LineChart height={150} xType="linear" xFormat={(x) => `#${Math.round(x)}`} yFormat={(y) => `${y.toFixed(1)}R`}
              bands={[{ id: "b", label: "±2 sd", lo: d.edge_filter.rows.map((r) => [r.k, r.level - 2 * r.sd]), hi: d.edge_filter.rows.map((r) => [r.k, r.level + 2 * r.sd]), color: "#d4ad62", opacity: 0.15 }]}
              series={[{ id: "lvl", label: "Filtered edge", color: "#d4ad62", points: d.edge_filter.rows.map((r) => [r.k, r.level]) }, { id: "zero", label: "Zero", color: "#6b6f77", dashed: true, points: [[1, 0], [d.edge_filter.rows.length, 0]] }]} />
            <p className="mt-1 text-[10.5px] text-ink-3">Your average result per trade (in units of the risk taken), weighted toward recent trades: now {d.edge_filter.level >= 0 ? "+" : ""}{d.edge_filter.level.toFixed(2)} R ± {(2 * d.edge_filter.sd).toFixed(2)}. The band is how unsure that number still is (Kalman filter).</p>
          </>
        ) : <p className="text-[11px] text-ink-3">Not enough trades yet.</p>}
      </Box>

      <Box title="Exposure through time" tag={d.exposure.length ? `net ${signed(d.exposure[d.exposure.length - 1].net)}` : ""} className="xl:col-span-12">
        {d.exposure.length > 1 ? (
          <LineChart height={140} yFormat={(y) => `${y < 0 ? "−" : ""}${usd(Math.abs(y))}`}
            series={[
              { id: "long", label: "Long", color: "#338ced", points: d.exposure.map((e) => [e.time, e.long]) },
              { id: "short", label: "Short", color: "#e76624", points: d.exposure.map((e) => [e.time, -e.short]) },
              { id: "net", label: "Net", color: "#d4ad62", points: d.exposure.map((e) => [e.time, e.net]) },
            ]} />
        ) : <p className="text-[11px] text-ink-3">No positions in the fills read.</p>}
      </Box>
      <p className="text-[10.5px] text-ink-3 xl:col-span-12">Account analytics from {d.fills_read} fills read through the API (shared with the other pages for 30 s, refreshed every minute) · updated {hhmm(d.retrieved_at)} UTC.</p>
    </div>
  );
}
