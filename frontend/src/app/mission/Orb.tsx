"use client";

/**
 * Risk orb: every mark is data.
 * - inner nodes: open positions (area ∝ notional; blue long, orange short; dashed spoke = no stop);
 * - chords between nodes: correlation of their 1-minute returns (opacity and width ∝ |ρ|, dashed if negative);
 * - outer ring: radial histogram of where the simulated equity paths end at the reset, in equity order
 *   clockwise from the top; bars below the loss floor are red; the white tick is the current equity.
 */

import type { CopilotView } from "@/lib/copilot";

const LONG = "#338ced";
const SHORT = "#e76624";
const INK = "#e6edf7";
const INK2 = "#8ea0b8";
const CRIT = "#eb6263";

export function Orb({ v }: { v: CopilotView }) {
  const S = 520, c = S / 2;
  const rNodes = 128, rRing = 182, ringLen = 62;
  const pos = v.positions;
  const notional = pos.map((p) => Math.abs(p.size * p.price));
  const maxN = Math.max(1, ...notional);
  const total = notional.reduce((a, b) => a + b, 0) || 1;
  const angle = (i: number) => -Math.PI / 2 + (2 * Math.PI * i) / Math.max(1, pos.length);
  const nodes = pos.map((p, i) => ({
    p, x: c + rNodes * Math.cos(angle(i)), y: c + rNodes * Math.sin(angle(i)),
    r: 7 + 20 * Math.sqrt(notional[i] / maxN), share: notional[i] / total,
  }));
  const bySymbol = new Map(nodes.map((n) => [n.p.symbol, n]));
  const corr = v.correlation;
  const chords: Array<{ a: (typeof nodes)[number]; b: (typeof nodes)[number]; rho: number }> = [];
  if (corr) {
    corr.markets.forEach((m1, i) => corr.markets.forEach((m2, j) => {
      const a = bySymbol.get(m1), b = bySymbol.get(m2);
      if (j > i && a && b && Math.abs(corr.matrix[i][j]) >= 0.05) chords.push({ a, b, rho: corr.matrix[i][j] });
    }));
  }
  const h = v.breach.end_histogram;
  const bins = h ? h.counts.length : 0;
  const maxC = h ? Math.max(1, ...h.counts) : 1;
  const lo = h ? h.edges[0] : 0, hi = h ? h.edges[h.edges.length - 1] : 1;
  const ringAngle = (eq: number) => -Math.PI / 2 + ((eq - lo) / Math.max(1e-9, hi - lo)) * 2 * Math.PI * 0.94;
  const polar = (a: number, r: number) => [c + r * Math.cos(a), c + r * Math.sin(a)] as const;
  const eqInRange = h && v.account.equity >= lo && v.account.equity <= hi;
  const floorInRange = h && v.account.floor >= lo && v.account.floor <= hi;
  return (
    <svg viewBox={`0 0 ${S} ${S}`} width="100%" role="img" aria-label="Risk orb: open positions, their correlations and where the simulated equity ends at the reset">
      <defs>
        <radialGradient id="orb-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0" stopColor="#123a66" stopOpacity="0.55" />
          <stop offset="1" stopColor="#060b16" stopOpacity="0" />
        </radialGradient>
      </defs>
      <circle cx={c} cy={c} r={rRing + ringLen + 6} fill="url(#orb-glow)" />
      <circle cx={c} cy={c} r={rNodes} fill="none" stroke="#1c2a40" strokeDasharray="2 5" />
      <circle cx={c} cy={c} r={rRing} fill="none" stroke="#1c2a40" />
      {h ? h.counts.map((n, i) => {
        const a0 = ringAngle(h.edges[i]), a1 = ringAngle(h.edges[i + 1]);
        const mid = (a0 + a1) / 2;
        const len = 3 + (ringLen * n) / maxC;
        const [x0, y0] = polar(mid, rRing + 2), [x1, y1] = polar(mid, rRing + 2 + len);
        const below = h.edges[i + 1] <= v.account.floor;
        return (
          <line key={i} x1={x0} y1={y0} x2={x1} y2={y1} stroke={below ? CRIT : LONG} strokeOpacity={n ? 0.55 + 0.45 * (n / maxC) : 0.15}
            strokeWidth={Math.max(2, ((2 * Math.PI * rRing) / Math.max(1, bins)) * 0.72)} strokeLinecap="butt">
            <title>{`${n} of ${v.breach.n_paths} paths end between $${Math.round(h.edges[i]).toLocaleString("en-US")} and $${Math.round(h.edges[i + 1]).toLocaleString("en-US")}`}</title>
          </line>
        );
      }) : null}
      {eqInRange ? (() => {
        const a = ringAngle(v.account.equity);
        const [x0, y0] = polar(a, rRing - 8), [x1, y1] = polar(a, rRing + ringLen + 10);
        return <line x1={x0} y1={y0} x2={x1} y2={y1} stroke={INK} strokeWidth={2} />;
      })() : null}
      {floorInRange ? (() => {
        const a = ringAngle(v.account.floor);
        const [x0, y0] = polar(a, rRing - 8), [x1, y1] = polar(a, rRing + ringLen + 10);
        return <line x1={x0} y1={y0} x2={x1} y2={y1} stroke={CRIT} strokeWidth={2} strokeDasharray="3 3" />;
      })() : null}
      {h ? (() => {
        const [tx, ty] = polar(-Math.PI / 2, rRing + ringLen + 18);
        return <text x={tx} y={ty} textAnchor="start" fontSize={10} fill={INK2} fontFamily="'IBM Plex Mono', monospace">{`$${Math.round(lo).toLocaleString("en-US")} ↻ $${Math.round(hi).toLocaleString("en-US")}`}</text>;
      })() : null}
      {chords.map(({ a, b, rho }, i) => (
        <path key={i} d={`M${a.x},${a.y} Q${c},${c} ${b.x},${b.y}`} fill="none" stroke={INK} strokeOpacity={0.15 + 0.7 * Math.abs(rho)}
          strokeWidth={1 + 3 * Math.abs(rho)} strokeDasharray={rho < 0 ? "4 4" : undefined}>
          <title>{`${a.p.symbol} – ${b.p.symbol}: correlation ${rho.toFixed(2)}`}</title>
        </path>
      ))}
      {nodes.map((n) => (
        <line key={`s-${n.p.market_id}`} x1={c} y1={c} x2={n.x} y2={n.y} stroke={n.p.side === "long" ? LONG : SHORT} strokeOpacity={0.55}
          strokeWidth={1 + 5 * n.share} strokeDasharray={n.p.stop_status === "none" || n.p.stop === null ? "3 4" : undefined} />
      ))}
      <circle cx={c} cy={c} r={36} fill="#0a1426" stroke="#2b3b55" />
      <text x={c} y={c - 6} textAnchor="middle" fontSize={9} letterSpacing={1.5} fill={INK2} fontFamily="'IBM Plex Mono', monospace">EQUITY</text>
      <text x={c} y={c + 11} textAnchor="middle" fontSize={13} fontWeight={600} fill={INK}>{`$${Math.round(v.account.equity).toLocaleString("en-US")}`}</text>
      {nodes.map((n) => {
        const outward = Math.atan2(n.y - c, n.x - c);
        const lx = n.x + Math.cos(outward) * (n.r + 8), ly = n.y + Math.sin(outward) * (n.r + 8);
        const anchor = Math.abs(Math.cos(outward)) < 0.3 ? "middle" : Math.cos(outward) > 0 ? "start" : "end";
        return (
          <g key={n.p.market_id}>
            <circle cx={n.x} cy={n.y} r={n.r} fill={n.p.side === "long" ? LONG : SHORT} fillOpacity={0.85} stroke="#060b16" strokeWidth={2}>
              <title>{`${n.p.symbol} ${n.p.side} ${n.p.size} @ ${n.p.price} · notional $${Math.round(Math.abs(n.p.size * n.p.price)).toLocaleString("en-US")}${n.p.stop === null ? " · no stop" : ` · stop ${n.p.stop}`}`}</title>
            </circle>
            <text x={lx} y={ly - 2} textAnchor={anchor} fontSize={12} fontWeight={600} fill={INK}>{n.p.symbol}</text>
            <text x={lx} y={ly + 11} textAnchor={anchor} fontSize={9.5} fill={INK2} fontFamily="'IBM Plex Mono', monospace">
              {n.p.stop_status === "unpriced" ? "NO FEED" : n.p.stop_status === "crossed" ? "STOP CROSSED" : n.p.stop === null ? "NO STOP" : `stop ${Math.round((n.p.p_stop ?? 0) * 100)}%`}
            </text>
          </g>
        );
      })}
      {pos.length === 0 ? <text x={c} y={c + 62} textAnchor="middle" fontSize={12} fill={INK2}>no open positions</text> : null}
    </svg>
  );
}
