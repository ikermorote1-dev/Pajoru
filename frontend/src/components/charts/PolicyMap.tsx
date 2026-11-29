"use client";

import { useMemo, useState } from "react";
import { Tooltip, useSize } from "./index";

/**
 * A grid of recommended risk per trade. Columns and rows are numeric axes (days, equity, start-of-day
 * equity); every cell is one risk level from a short list, so colours are discrete and the legend lists
 * exactly the levels that appear. Empty cells (null) are states that are lost, passed or out of reach.
 */

const STOPS = ["#1f2a30", "#24414a", "#2c5a5f", "#3f7468", "#6b8f5e", "#a7a456", "#f2b544", "#df8a4c", "#e46a45", "#e5534b"];

export function riskColour(risk: number, levels: number[]): string {
  if (risk <= 0) return "#10141a";
  const positive = levels.filter((l) => l > 0);
  const i = positive.indexOf(risk);
  const t = positive.length > 1 ? Math.max(0, i) / (positive.length - 1) : 1;
  return STOPS[Math.min(STOPS.length - 1, Math.round(t * (STOPS.length - 1)))];
}

export interface PolicyMapProps {
  /** values[row][col]; row 0 is drawn at the bottom */
  values: Array<Array<number | null>>;
  xs: number[];
  ys: number[];
  levels: number[];
  xLabel: string;
  yLabel: string;
  xFormat: (v: number) => string;
  yFormat: (v: number) => string;
  /** extra numbers shown in the tooltip, same shape as values */
  extra?: { label: string; values: Array<Array<number | null>>; format: (v: number) => string };
  marker?: { x: number; y: number; label: string } | null;
  diagonal?: boolean;
  hLines?: Array<{ y: number; label: string; tone: "critical" | "good" | "muted" }>;
  height?: number;
  ariaLabel: string;
}

const TONE = { critical: "#ea5f5f", good: "#3ecf8e", muted: "#868a92" };

export function PolicyMap({ values, xs, ys, levels, xLabel, yLabel, xFormat, yFormat, extra, marker, diagonal, hLines = [], height = 420, ariaLabel }: PolicyMapProps) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<{ r: number; c: number; px: number; py: number } | null>(null);
  const m = { l: 58, r: 12, t: 10, b: 40 };
  const w = Math.max(0, width - m.l - m.r), h = height - m.t - m.b;
  const nx = xs.length, ny = ys.length;
  const cw = nx ? w / nx : 0, ch = ny ? h / ny : 0;
  const xPos = (v: number) => {
    if (nx < 2) return cw / 2;
    return ((v - xs[0]) / (xs[nx - 1] - xs[0])) * (w - cw) + cw / 2;
  };
  const yPos = (v: number) => {
    if (ny < 2) return h - ch / 2;
    return h - (((v - ys[0]) / (ys[ny - 1] - ys[0])) * (h - ch) + ch / 2);
  };
  const xTicks = useMemo(() => pickTicks(xs, Math.max(2, Math.floor(w / 70))), [xs, w]);
  const yTicks = useMemo(() => pickTicks(ys, Math.max(2, Math.floor(h / 34))), [ys, h]);
  const present = useMemo(() => {
    const seen = new Set<number>();
    values.forEach((row) => row.forEach((v) => { if (v !== null) seen.add(v); }));
    return levels.filter((l) => seen.has(l));
  }, [values, levels]);
  const cell = hover ? values[hover.r]?.[hover.c] : null;

  return (
    <div ref={ref} className="relative">
      {width > 0 ? (
        <svg width={width} height={height} role="img" aria-label={ariaLabel}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
            const px = e.clientX - rect.left - m.l, py = e.clientY - rect.top - m.t;
            const c = Math.floor(px / cw), r = ny - 1 - Math.floor(py / ch);
            setHover(c >= 0 && c < nx && r >= 0 && r < ny ? { r, c, px: px + m.l, py: py + m.t } : null);
          }}>
          <g transform={`translate(${m.l},${m.t})`}>
            <rect width={w} height={h} fill="#0d1015" />
            {values.map((row, r) => row.map((v, c) => (v === null ? null : (
              <rect key={`${r}-${c}`} x={c * cw} y={h - (r + 1) * ch} width={Math.ceil(cw) + 0.5} height={Math.ceil(ch) + 0.5} fill={riskColour(v, levels)} />
            ))))}
            {diagonal && nx > 1 && ny > 1 ? (
              <line x1={xPos(Math.max(xs[0], ys[0]))} y1={yPos(Math.max(xs[0], ys[0]))} x2={xPos(Math.min(xs[nx - 1], ys[ny - 1]))} y2={yPos(Math.min(xs[nx - 1], ys[ny - 1]))}
                stroke="#e9edf2" strokeOpacity={0.55} strokeDasharray="4 4" />
            ) : null}
            {hLines.map((l) => (
              <g key={l.label}>
                <line x1={0} x2={w} y1={yPos(l.y)} y2={yPos(l.y)} stroke={TONE[l.tone]} strokeWidth={1.2} strokeDasharray={l.tone === "muted" ? "3 4" : undefined} />
                <rect x={4} y={yPos(l.y) - 17} width={l.label.length * 5.9 + 10} height={14} rx={2} fill="#0d1015" fillOpacity={0.85} />
                <text x={9} y={yPos(l.y) - 6.5} textAnchor="start" fontSize={10.5} fill={l.tone === "muted" ? "#b1b4ba" : TONE[l.tone]}>{l.label}</text>
              </g>
            ))}
            {marker ? (
              <g transform={`translate(${xPos(marker.x)},${yPos(marker.y)})`}>
                <circle r={7} fill="none" stroke="#e9edf2" strokeWidth={2} />
                <circle r={2.5} fill="#e9edf2" />
                <text x={11} y={4} fontSize={11} fontWeight={600} fill="#e9edf2">{marker.label}</text>
              </g>
            ) : null}
            {xTicks.map((v) => (
              <text key={`x${v}`} x={xPos(v)} y={h + 16} textAnchor="middle" fontSize={10.5} fill="#868a92">{xFormat(v)}</text>
            ))}
            {yTicks.map((v) => (
              <text key={`y${v}`} x={-8} y={yPos(v) + 3.5} textAnchor="end" fontSize={10.5} fill="#868a92">{yFormat(v)}</text>
            ))}
            <text x={w / 2} y={h + 34} textAnchor="middle" fontSize={11} fill="#b1b4ba">{xLabel}</text>
            <text transform={`translate(${-46},${h / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fill="#b1b4ba">{yLabel}</text>
            {hover ? <rect x={hover.c * cw} y={h - (hover.r + 1) * ch} width={cw} height={ch} fill="none" stroke="#e9edf2" strokeWidth={1.2} /> : null}
          </g>
        </svg>
      ) : <div style={{ height }} />}
      {hover ? (
        <Tooltip x={hover.px} y={hover.py} width={width}>
          <div className="text-ink-3">{xLabel}: <span className="text-ink">{xFormat(xs[hover.c])}</span></div>
          <div className="text-ink-3">{yLabel}: <span className="text-ink">{yFormat(ys[hover.r])}</span></div>
          <div className="mt-1 text-ink">{cell === null || cell === undefined ? "no decision (lost, passed or out of reach)" : cell === 0 ? "skip this trade" : `risk ${(cell * 100).toFixed(2)} % per trade`}</div>
          {extra && extra.values[hover.r]?.[hover.c] != null ? <div className="text-ink-3">{extra.label}: <span className="text-ink">{extra.format(extra.values[hover.r][hover.c] as number)}</span></div> : null}
        </Tooltip>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-3">
        <span>Risk per trade</span>
        {present.map((l) => (
          <span key={l} className="inline-flex items-center gap-1">
            <span className="inline-block h-2.5 w-4 rounded-[2px] border border-line" style={{ background: riskColour(l, levels) }} />
            {l === 0 ? "skip" : `${(l * 100).toFixed(l < 0.01 ? 2 : 1)} %`}
          </span>
        ))}
      </div>
    </div>
  );
}

function pickTicks(vals: number[], count: number): number[] {
  if (!vals.length) return [];
  const step = Math.max(1, Math.ceil(vals.length / count));
  const out: number[] = [];
  for (let i = 0; i < vals.length; i += step) out.push(vals[i]);
  return out;
}
