"use client";

/**
 * Pass Map: a win rate × payoff heatmap of simulated evaluation odds with three overlays — the break-even
 * line (expectancy after costs = 0), the line where the odds reach the target, and the trader's position
 * with its bootstrap cloud. Sequential single-hue ramp (magnitude), per-cell hover, legend for every overlay.
 */

import * as d3 from "d3";
import { useState } from "react";
import { SERIES, Tooltip, useSize } from "@/components/charts";

export type Layer = "p_pass" | "p_fail_daily" | "p_fail_drawdown" | "p_unresolved" | "median_days_to_pass";

export interface PassMapData {
  axes: { win_rates: number[]; payoffs: number[] };
  layers: Record<Exclude<Layer, "median_days_to_pass">, number[][]> & { median_days_to_pass: Array<Array<number | null>> };
  target_p_pass: number;
  required_win_rate: Array<{ payoff: number; win_rate: number | null; at_grid_edge: boolean }>;
  breakeven_win_rate: Array<{ payoff: number; win_rate: number }>;
  cost_per_trade_r?: number;
}

export interface MapPoint { win_rate: number; payoff: number; label: string; cloud?: Array<[number, number]>; needed_win_rate?: number | null; needed_payoff?: number | null }

const RAMP = d3.interpolateRgb("#1e2a3a", "#9dc8f7");
const POINT = SERIES[4];
const BREAKEVEN = SERIES[1];
const INK_STRONG = "#e6edf7";
const SURFACE = "#141518";

export const LAYER_LABEL: Record<Layer, string> = {
  p_pass: "Chance of passing",
  p_fail_daily: "Chance of failing on the daily loss limit",
  p_fail_drawdown: "Chance of failing on the drawdown floor",
  p_unresolved: "Chance of still trading at the end",
  median_days_to_pass: "Median days to pass",
};

const pctFmt = (v: number) => `${Math.round(v * 100)} %`;

export function PassMap({ data, layer, point }: { data: PassMapData; layer: Layer; point?: MapPoint | null }) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<{ r: number; c: number } | null>(null);
  const ws = data.axes.win_rates;
  const bs = data.axes.payoffs;
  const m = { top: 8, right: 12, bottom: 44, left: 56 };
  const iw = Math.max(10, width - m.left - m.right);
  const cw = iw / bs.length;
  const ch = Math.max(12, Math.min(30, (iw * 0.62) / ws.length));
  const ih = ch * ws.length;
  // piecewise-linear scales through the cell centres, so overlays line up even on uneven axes
  const x = d3.scaleLinear().domain(bs).range(bs.map((_, i) => i * cw + cw / 2)).clamp(true);
  const y = d3.scaleLinear().domain(ws).range(ws.map((_, i) => ih - (i * ch + ch / 2))).clamp(true);
  const values = data.layers[layer] as Array<Array<number | null>>;
  const isDays = layer === "median_days_to_pass";
  const flat = values.flat().filter((v): v is number => v !== null && Number.isFinite(v));
  const domain: [number, number] = isDays ? [d3.min(flat) ?? 0, d3.max(flat) ?? 1] : [0, 1];
  // fewer days is better: darker for long waits, brighter for fast passes, like the pass layer
  const color = (v: number) => RAMP(isDays ? 1 - (v - domain[0]) / Math.max(1e-9, domain[1] - domain[0]) : v);
  const fmt = isDays ? (v: number) => `${Math.round(v)} d` : pctFmt;
  const req = data.required_win_rate.filter((d) => d.win_rate !== null) as Array<{ payoff: number; win_rate: number }>;
  const line = d3.line<{ payoff: number; win_rate: number }>().x((d) => x(d.payoff)).y((d) => y(d.win_rate));
  const xEvery = Math.ceil(bs.length / Math.max(1, Math.floor(iw / 44)));
  const yEvery = Math.ceil(ws.length / Math.max(1, Math.floor(ih / 22)));
  const cell = hover ? { w: ws[hover.r], b: bs[hover.c] } : null;
  const inRange = (v: number, axis: number[]) => v >= axis[0] && v <= axis[axis.length - 1];
  return (
    <div ref={ref} className="relative w-full">
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-ink-2">
        <span className="inline-flex items-center gap-1.5"><svg width="18" height="8" aria-hidden><line x1="0" x2="18" y1="4" y2="4" stroke={INK_STRONG} strokeWidth="2" /></svg>{`${pctFmt(data.target_p_pass)} chance of passing`}</span>
        <span className="inline-flex items-center gap-1.5"><svg width="18" height="8" aria-hidden><line x1="0" x2="18" y1="4" y2="4" stroke={BREAKEVEN} strokeWidth="2" strokeDasharray="4 3" /></svg>{data.cost_per_trade_r ? "Break-even after costs" : "Break-even"}</span>
        {point ? <span className="inline-flex items-center gap-1.5"><svg width="12" height="12" aria-hidden><circle cx="6" cy="6" r="4.5" fill={POINT} stroke={SURFACE} strokeWidth="2" /></svg>{point.label}</span> : null}
        {point?.cloud?.length ? <span className="inline-flex items-center gap-1.5"><svg width="12" height="12" aria-hidden><circle cx="6" cy="6" r="2.5" fill={INK_STRONG} fillOpacity={0.6} /></svg>Same trades, other luck (bootstrap)</span> : null}
      </div>
      {width > 0 ? (
        <svg width={width} height={ih + m.top + m.bottom} role="img" aria-label={`Pass Map: ${LAYER_LABEL[layer]} by win rate and payoff`}>
          <g transform={`translate(${m.left},${m.top})`}>
            {values.map((row, r) => row.map((v, c) => (
              <rect key={`${r}-${c}`} x={c * cw + 1} y={ih - (r + 1) * ch + 1} width={Math.max(1, cw - 2)} height={Math.max(1, ch - 2)} rx={2}
                fill={v === null || !Number.isFinite(v) ? "#1c1e22" : color(v)} stroke={hover?.r === r && hover?.c === c ? INK_STRONG : "none"}
                onMouseEnter={() => setHover({ r, c })} onMouseLeave={() => setHover(null)} />
            )))}
            <path d={line(data.breakeven_win_rate.filter((d) => inRange(d.win_rate, ws))) ?? ""} fill="none" stroke={BREAKEVEN} strokeWidth={2} strokeDasharray="4 3" className="pointer-events-none" />
            <path d={line(req) ?? ""} fill="none" stroke={SURFACE} strokeWidth={4} className="pointer-events-none" />
            <path d={line(req) ?? ""} fill="none" stroke={INK_STRONG} strokeWidth={2} className="pointer-events-none" />
            {point?.cloud?.map(([b, w], i) => <circle key={i} cx={x(b)} cy={y(w)} r={1.8} fill={INK_STRONG} fillOpacity={0.45} className="pointer-events-none" />)}
            {point ? (
              <g className="pointer-events-none">
                {point.needed_win_rate != null && point.needed_win_rate > point.win_rate ? (
                  <line x1={x(point.payoff)} x2={x(point.payoff)} y1={y(point.win_rate)} y2={y(point.needed_win_rate)} stroke={POINT} strokeWidth={2} strokeDasharray="2 3" />
                ) : null}
                {point.needed_payoff != null && point.needed_payoff > point.payoff ? (
                  <line x1={x(point.payoff)} x2={x(point.needed_payoff)} y1={y(point.win_rate)} y2={y(point.win_rate)} stroke={POINT} strokeWidth={2} strokeDasharray="2 3" />
                ) : null}
                <circle cx={x(point.payoff)} cy={y(point.win_rate)} r={7} fill={POINT} stroke={SURFACE} strokeWidth={2} />
                <text x={x(point.payoff) + 11} y={y(point.win_rate)} dy="0.32em" fontSize={11} fontWeight={600} fill={INK_STRONG} stroke={SURFACE} strokeWidth={3} paintOrder="stroke">{point.label}</text>
              </g>
            ) : null}
            {ws.map((w, i) => (i % yEvery === 0 ? <text key={w} x={-8} y={ih - (i * ch + ch / 2)} dy="0.32em" textAnchor="end" fontSize={10} fill="var(--chart-ink)">{pctFmt(w)}</text> : null))}
            {bs.map((b, i) => (i % xEvery === 0 ? <text key={b} x={i * cw + cw / 2} y={ih + 14} textAnchor="middle" fontSize={10} fill="var(--chart-ink)">{b.toFixed(2).replace(/0$/, "")}</text> : null))}
            <text x={iw / 2} y={ih + 34} textAnchor="middle" fontSize={11} fill="var(--chart-ink)">Payoff: average win ÷ average loss</text>
            <text transform={`translate(${-44},${ih / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fill="var(--chart-ink)">Win rate</text>
          </g>
        </svg>
      ) : null}
      <div className="mt-1 flex items-center gap-2 text-[10px] text-ink-3">
        <span>{LAYER_LABEL[layer]}:</span>
        <span className="num">{isDays ? fmt(domain[1]) : fmt(domain[0])}</span>
        <div className="h-2 w-32 rounded" style={{ background: "linear-gradient(90deg,#1e2a3a,#9dc8f7)" }} />
        <span className="num">{isDays ? fmt(domain[0]) : fmt(domain[1])}</span>
      </div>
      {hover && cell ? (
        <Tooltip x={hover.c * cw + m.left} y={ih - (hover.r + 1) * ch + m.top} width={width}>
          <p className="text-ink">Win rate {+(cell.w * 100).toFixed(1)} % · payoff {cell.b}</p>
          <p className="num text-ink-2">Pass {pctFmt(data.layers.p_pass[hover.r][hover.c])}</p>
          <p className="num text-ink-2">Daily-loss fail {pctFmt(data.layers.p_fail_daily[hover.r][hover.c])} · drawdown fail {pctFmt(data.layers.p_fail_drawdown[hover.r][hover.c])}</p>
          <p className="num text-ink-3">{data.layers.median_days_to_pass[hover.r][hover.c] === null ? "no simulated pass" : `median ${data.layers.median_days_to_pass[hover.r][hover.c]} days to pass`}</p>
        </Tooltip>
      ) : null}
    </div>
  );
}
