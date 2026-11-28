"use client";

/**
 * Trader Card: a 1200 × 630 SVG (the size of a social preview). Literal colours and system font fallbacks,
 * so the same SVG can be exported to PNG in the browser.
 */

import type { Ref } from "react";
import { type Card, day, EDGE_LABEL, EDGE_TONE, money, pctText, ramp } from "@/lib/card";

const INK = "#e6edf7";
const INK2 = "#8ea0b8";
const INK3 = "#64748b";
const LINE = "#2a2c31";
const ACCENT = "#d4ad62";
const POINT = "#e24d8b";
const BREAKEVEN = "#e76624";
const SANS = "system-ui, -apple-system, 'Segoe UI', Arial, sans-serif";
const MONO = "ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace";

function Label({ x, y, children }: { x: number; y: number; children: string }) {
  return <text x={x} y={y} fontFamily={SANS} fontSize={13} fill={INK2}>{children}</text>;
}

function Figure({ x, y, label, value, hint, tone = INK }: { x: number; y: number; label: string; value: string; hint?: string; tone?: string }) {
  return (
    <g>
      <Label x={x} y={y}>{label}</Label>
      <text x={x} y={y + 32} fontFamily={SANS} fontSize={27} fontWeight={600} fill={tone}>{value}</text>
      {hint ? <text x={x} y={y + 52} fontFamily={SANS} fontSize={12.5} fill={INK3}>{hint}</text> : null}
    </g>
  );
}

function MiniMap({ card, x0, y0, w, h }: { card: Card; x0: number; y0: number; w: number; h: number }) {
  const m = card.map;
  if (!m) {
    return (
      <g>
        <rect x={x0} y={y0} width={w} height={h} rx={10} fill="#1c1e22" />
        <text x={x0 + w / 2} y={y0 + h / 2 - 8} textAnchor="middle" fontFamily={SANS} fontSize={16} fill={INK2}>No position yet</text>
        <text x={x0 + w / 2} y={y0 + h / 2 + 16} textAnchor="middle" fontFamily={SANS} fontSize={13} fill={INK3}>{card.odds_needs ?? ""}</text>
      </g>
    );
  }
  const rows = m.win_rates.length, cols = m.payoffs.length;
  const cw = w / cols, ch = h / rows;
  const [w0, w1] = [m.win_rates[0], m.win_rates[rows - 1]];
  const [b0, b1] = [m.payoffs[0], m.payoffs[cols - 1]];
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const X = (b: number) => x0 + cw / 2 + ((clamp(b, b0, b1) - b0) / (b1 - b0)) * (cols - 1) * cw;
  const Y = (p: number) => y0 + h - ch / 2 - ((clamp(p, w0, w1) - w0) / (w1 - w0)) * (rows - 1) * ch;
  const path = (pts: Array<{ payoff: number; win_rate: number | null }>) =>
    pts.filter((d): d is { payoff: number; win_rate: number } => d.win_rate !== null && d.win_rate >= w0 && d.win_rate <= w1)
      .map((d, i) => `${i ? "L" : "M"}${X(d.payoff).toFixed(1)},${Y(d.win_rate).toFixed(1)}`).join("");
  const px = X(m.point.payoff), py = Y(m.point.win_rate);
  return (
    <g>
      {m.p_pass.map((row, r) => row.map((v, c) => (
        <rect key={`${r}-${c}`} x={x0 + c * cw + 1} y={y0 + h - (r + 1) * ch + 1} width={cw - 2} height={ch - 2} rx={2} fill={ramp(v)} />
      )))}
      <path d={path(m.breakeven_win_rate)} fill="none" stroke={BREAKEVEN} strokeWidth={2} strokeDasharray="5 4" />
      <path d={path(m.required_win_rate)} fill="none" stroke="#131416" strokeWidth={4.5} />
      <path d={path(m.required_win_rate)} fill="none" stroke={INK} strokeWidth={2.2} />
      {m.cloud.map(([b, wr], i) => <circle key={i} cx={X(b)} cy={Y(wr)} r={1.9} fill={INK} fillOpacity={0.5} />)}
      <circle cx={px} cy={py} r={8.5} fill={POINT} stroke="#131416" strokeWidth={2.5} />
      <text x={px + (px > x0 + w - 60 ? -14 : 14)} y={py + 5} textAnchor={px > x0 + w - 60 ? "end" : "start"} fontFamily={SANS} fontSize={14} fontWeight={600} fill={INK} stroke="#131416" strokeWidth={3.5} paintOrder="stroke">You</text>
      {[w0, (w0 + w1) / 2, w1].map((p) => <text key={p} x={x0 - 8} y={Y(p) + 4} textAnchor="end" fontFamily={MONO} fontSize={11} fill={INK3}>{Math.round(p * 100)}%</text>)}
      {[b0, (b0 + b1) / 2, b1].map((b) => <text key={b} x={X(b)} y={y0 + h + 16} textAnchor="middle" fontFamily={MONO} fontSize={11} fill={INK3}>{Number(b.toFixed(2))}</text>)}
      <text x={x0 + w / 2} y={y0 + h + 32} textAnchor="middle" fontFamily={SANS} fontSize={11.5} fill={INK3}>↑ win rate · → payoff (average win ÷ average loss)</text>
    </g>
  );
}

export function TraderCard({ card, svgRef, className }: { card: Card; svgRef?: Ref<SVGSVGElement>; className?: string }) {
  const sandbox = card.environment === "sandbox";
  const t = card.trades;
  const o = card.odds;
  const rd = card.rules_distance;
  const edgeTone = EDGE_TONE[card.edge.code];
  const edgeText = `${EDGE_LABEL[card.edge.code]}${card.edge.mean !== null ? ` · ${money(card.edge.mean, true)} per trade` : ""}${card.edge.ci95 ? ` (95 % CI ${money(card.edge.ci95[0], true)} … ${money(card.edge.ci95[1], true)})` : ""}`;
  const r = card.rules;
  const rulesText = `Rules: ${r.profit_target_pct ? pctText(r.profit_target_pct) : "no"} target · ${r.daily_loss_pct ? pctText(r.daily_loss_pct) : "no"} daily loss · ${pctText(r.max_drawdown_pct)} ${r.drawdown_type} drawdown${o ? ` · ${pctText(o.risk_per_trade, 2)} avg loss per trade` : ""}`;
  const daily = rd.closest_to_daily_floor !== null && rd.daily_allowance ? `${pctText(rd.closest_to_daily_floor / rd.daily_allowance)} of limit left` : "—";
  const dd = rd.closest_to_drawdown_floor !== null ? `${pctText(rd.closest_to_drawdown_floor / rd.drawdown_allowance)} of floor left` : "—";
  const badge = sandbox ? "Sandbox, simulated balance" : "Live account";
  const badgeTone = sandbox ? "#e5b13a" : "#3ecf8e";
  const facts = [
    { label: "Best market", v: card.best_market },
    { label: "Worst market", v: card.worst_market },
    { label: "Best hour", v: card.best_hour },
  ];
  return (
    <svg ref={svgRef} xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630" width="100%" role="img" className={className}
      aria-label={`Trader Card: ${o ? `${pctText(o.p_pass)} simulated chance of passing, ` : ""}${t.count} trades, ${EDGE_LABEL[card.edge.code]}`}>
      <defs>
        <linearGradient id="tc-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#1a1b1e" />
          <stop offset="1" stopColor="#111214" />
        </linearGradient>
      </defs>
      <rect x={0} y={0} width={1200} height={630} rx={28} fill="url(#tc-bg)" />
      <rect x={1} y={1} width={1198} height={628} rx={27} fill="none" stroke={LINE} strokeWidth={2} />

      <rect x={48} y={38} width={26} height={26} rx={6} fill={ACCENT} />
      <path d="M57 58V44h5a4.5 4.5 0 0 1 0 9h-5" fill="none" stroke="#1a1408" strokeWidth={2.6} strokeLinecap="round" strokeLinejoin="round" />
      <text x={84} y={58} fontFamily={SANS} fontSize={19} fontWeight={600} fill={INK}>Pajoru</text>
      <text x={156} y={58} fontFamily={SANS} fontSize={15} fill={INK2}>trader card</text>
      <rect x={1152 - (badge.length * 7.6 + 30)} y={36} width={badge.length * 7.6 + 30} height={30} rx={15} fill={badgeTone} fillOpacity={0.14} stroke={badgeTone} strokeOpacity={0.7} />
      <text x={1152 - (badge.length * 7.6 + 30) / 2} y={56} textAnchor="middle" fontFamily={SANS} fontSize={13.5} fill={badgeTone}>{badge}</text>
      <text x={48} y={96} fontFamily={SANS} fontSize={20} fontWeight={600} fill={INK}>{card.account.number ?? "MyFundedPerps account"}</text>
      <text x={48} y={120} fontFamily={SANS} fontSize={14} fill={INK2}>{`${day(card.period.first_trade)} → ${day(card.period.last_trade)} · ${t.count} trades · ${card.period.trading_days} trading days · start ${money(card.account.starting_balance)}`}</text>

      <Label x={48} y={168}>Chance of passing the evaluation</Label>
      {o ? <text x={44} y={258} fontFamily={SANS} fontSize={96} fontWeight={600} fill={INK}>{pctText(o.p_pass)}</text>
        : <text x={48} y={240} fontFamily={SANS} fontSize={42} fontWeight={600} fill={INK3}>Not enough trades yet</text>}
      <text x={48} y={288} fontFamily={SANS} fontSize={14} fill={INK2}>
        {o ? `simulated from ${o.basis === "own_trades" ? "your own trades" : "your win rate and payoff"} · 95 % CI ${pctText(o.ci95[0])}–${pctText(o.ci95[1])}${o.median_days_to_pass !== null ? ` · median ${Math.round(o.median_days_to_pass)} trading days` : ""}` : card.odds_needs ?? ""}
      </text>
      <text x={48} y={312} fontFamily={SANS} fontSize={12.5} fill={INK3}>{rulesText}</text>

      <rect x={48} y={332} width={Math.min(572, edgeText.length * 7.1 + 32)} height={34} rx={17} fill={edgeTone} fillOpacity={0.12} stroke={edgeTone} strokeOpacity={0.65} />
      <circle cx={66} cy={349} r={4.5} fill={edgeTone} />
      <text x={80} y={354} fontFamily={SANS} fontSize={13.5} fill={INK}>{edgeText}</text>

      <Figure x={48} y={404} label="Win rate" value={pctText(t.win_rate)} hint={`payoff ${t.payoff === null ? "—" : t.payoff.toFixed(2)}`} />
      <Figure x={238} y={404} label="Net result" value={money(t.net_pnl, true)} hint={t.return_pct === null ? undefined : `${t.return_pct >= 0 ? "+" : ""}${(t.return_pct * 100).toFixed(2)} % of start`} tone={t.net_pnl >= 0 ? "#3ecf8e" : "#eb6263"} />
      <Figure x={438} y={404} label="Commissions" value={money(t.commissions)} hint={t.other_charges ? `other charges ${money(t.other_charges, true)}` : "paid on every fill"} />
      <Figure x={48} y={486} label="Daily floor, worst day" value={daily} hint={rd.closest_to_daily_floor === null ? undefined : `${money(rd.closest_to_daily_floor)} of ${money(rd.daily_allowance)}`} />
      <Figure x={330} y={486} label="Drawdown floor, worst" value={dd} hint={rd.closest_to_drawdown_floor === null ? undefined : `${money(rd.closest_to_drawdown_floor)} of ${money(rd.drawdown_allowance)} · ${rd.breaches} breaches`} />

      <rect x={652} y={150} width={500} height={344} rx={18} fill="#17181b" stroke={LINE} />
      <Label x={676} y={178}>Where you stand on the pass map</Label>
      <MiniMap card={card} x0={712} y0={194} w={420} h={248} />

      {facts.map((f, i) => (
        <g key={f.label}>
          <Label x={652 + i * 170} y={530}>{f.label}</Label>
          <text x={652 + i * 170} y={556} fontFamily={SANS} fontSize={17} fontWeight={600} fill={INK}>{f.v ? f.v.name : "—"}</text>
          <text x={652 + i * 170} y={576} fontFamily={SANS} fontSize={12.5} fill={f.v ? (f.v.net >= 0 ? "#3ecf8e" : "#eb6263") : INK3}>{f.v ? `${money(f.v.net, true)} · ${f.v.trades} trade${f.v.trades === 1 ? "" : "s"}` : "needs 2+ groups"}</text>
        </g>
      ))}

      <line x1={48} x2={1152} y1={594} y2={594} stroke={LINE} />
      <text x={48} y={614} fontFamily={MONO} fontSize={11} fill={INK3}>{`Read-only from the MyFundedPerps API · computed by Pajoru ${card.engine_version} on ${day(card.computed_at)} · SHA-256 ${card.fingerprint.sha256.slice(0, 12)}…`}</text>
      <text x={1152} y={614} textAnchor="end" fontFamily={SANS} fontSize={11.5} fill={INK3}>Past trades and simulated odds. Not investment advice.</text>
    </svg>
  );
}
