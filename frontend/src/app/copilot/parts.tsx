"use client";

import * as d3 from "d3";
import { useState } from "react";
import { Tooltip, useSize } from "@/components/charts";

/** Zones of the gauge; a stretched scale so that 1 % and 5 % are readable next to 50 %. */
const STOPS = [0, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1];
const scale = d3.scaleLinear().domain(STOPS).range(STOPS.map((_, i) => i / (STOPS.length - 1))).clamp(true);
export const riskTone = (p: number) => (p < 0.02 ? "good" : p < 0.1 ? "warning" : "critical") as "good" | "warning" | "critical";
const TONE = { good: "#3ecf8e", warning: "#e5b13a", critical: "#eb6263" };

export function RiskGauge({ p, se, label, lowerBound = false }: { p: number; se: number; label: string; lowerBound?: boolean }) {
  const w = 420, h = 214, cx = w / 2, cy = 182, r = 150;
  const ang = (v: number) => Math.PI * (1 - scale(v)); // left (0) → right (1)
  const pt = (v: number, rr: number) => [cx + rr * Math.cos(ang(v)), cy - rr * Math.sin(ang(v))];
  const arc = (a: number, b: number, color: string) => {
    const [x0, y0] = pt(a, r), [x1, y1] = pt(b, r);
    return <path key={`${a}`} d={`M${x0},${y0} A${r},${r} 0 0 1 ${x1},${y1}`} stroke={color} strokeWidth={18} fill="none" strokeOpacity={0.85} />;
  };
  const tone = riskTone(p);
  const [nx, ny] = pt(p, r - 26);
  const base = p >= 0.995 ? "≈ 100 %" : p < 0.001 && p > 0 ? "< 0.1 %" : `${(p * 100).toFixed(p < 0.1 ? 1 : 0)} %`;
  const pct = lowerBound ? `≥ ${base}` : base;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" role="img" aria-label={`${label}: ${pct}`} className="max-w-md">
      {arc(0, 0.02, TONE.good)}
      {arc(0.02, 0.1, TONE.warning)}
      {arc(0.1, 1, TONE.critical)}
      {[0, 0.01, 0.05, 0.1, 0.25, 0.5, 1].map((v) => {
        const [x, y] = pt(v, r + 20);
        return <text key={v} x={x} y={y} textAnchor="middle" dy="0.32em" fontSize={11} fill="var(--chart-ink)">{v === 0 ? "0" : `${v * 100}%`}</text>;
      })}
      <line x1={cx} y1={cy} x2={nx} y2={ny} stroke="#ececec" strokeWidth={4} strokeLinecap="round" />
      <circle cx={cx} cy={cy} r={9} fill="#ececec" />
      <text x={cx} y={cy - 46} textAnchor="middle" fontSize={44} fontWeight={600} fill={TONE[tone]}>{pct}</text>
      <text x={cx} y={cy - 22} textAnchor="middle" fontSize={11} fill="var(--chart-ink)">{`± ${(se * 196).toFixed(1)} pts (95 % Monte Carlo)`}</text>
    </svg>
  );
}

export interface ReliabilityBin { bin: [number, number]; n: number; mean_forecast: number; observed: number; observed_ci95: [number, number] }

/** Reliability diagram: forecast vs how often it happened, with Wilson intervals; the diagonal is perfect. */
export function Reliability({ bins }: { bins: ReliabilityBin[] }) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const m = { top: 10, right: 12, bottom: 36, left: 46 };
  const size = Math.min(width, 380);
  const iw = Math.max(10, size - m.left - m.right), ih = iw;
  const x = d3.scaleLinear().domain([0, 1]).range([0, iw]);
  const y = d3.scaleLinear().domain([0, 1]).range([ih, 0]);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <div ref={ref} className="relative w-full">
      {width > 0 ? (
        <svg width={size} height={ih + m.top + m.bottom} role="img" aria-label="Reliability diagram of the breach forecasts">
          <g transform={`translate(${m.left},${m.top})`}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={0} x2={iw} y1={y(t)} y2={y(t)} stroke="var(--chart-grid)" />
                <text x={-8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={10} fill="var(--chart-ink)">{`${t * 100}%`}</text>
                <text x={x(t)} y={ih + 14} textAnchor="middle" fontSize={10} fill="var(--chart-ink)">{`${t * 100}%`}</text>
              </g>
            ))}
            <line x1={0} y1={ih} x2={iw} y2={0} stroke="var(--chart-axis)" strokeDasharray="4 3" />
            {bins.map((b, i) => (
              <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                <line x1={x(b.mean_forecast)} x2={x(b.mean_forecast)} y1={y(b.observed_ci95[0])} y2={y(b.observed_ci95[1])} stroke="#9dc8f7" strokeWidth={2} />
                <circle cx={x(b.mean_forecast)} cy={y(b.observed)} r={Math.max(4, Math.min(11, Math.sqrt(b.n)))} fill="#338ced" stroke="#141518" strokeWidth={2} />
                <rect x={x(b.mean_forecast) - 12} y={0} width={24} height={ih} fill="transparent" />
              </g>
            ))}
            <text x={iw / 2} y={ih + 30} textAnchor="middle" fontSize={11} fill="var(--chart-ink)">Forecast breach probability</text>
            <text transform={`translate(-36,${ih / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fill="var(--chart-ink)">How often it happened</text>
          </g>
        </svg>
      ) : null}
      {hover !== null ? (
        <Tooltip x={x(bins[hover].mean_forecast) + m.left} y={y(bins[hover].observed) + m.top} width={size}>
          <p className="text-ink">Forecast {(bins[hover].mean_forecast * 100).toFixed(1)} % · {bins[hover].n} situations</p>
          <p className="num text-ink-2">Happened {(bins[hover].observed * 100).toFixed(1)} % (95 % CI {(bins[hover].observed_ci95[0] * 100).toFixed(0)}–{(bins[hover].observed_ci95[1] * 100).toFixed(0)} %)</p>
        </Tooltip>
      ) : null}
    </div>
  );
}
