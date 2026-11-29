"use client";

/**
 * D3-computed, React-rendered SVG charts.
 * Mark specs (dataviz method): 2px lines, recessive grid, one y-axis per chart, legend for ≥ 2 series,
 * crosshair + tooltip on line charts, per-mark hover on bars and cells, text in text inks only.
 */

import * as d3 from "d3";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";

export const SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const GRID = "var(--chart-grid)";
const AXIS = "var(--chart-axis)";
const INK = "var(--chart-ink)";

export type Point = [number, number];

export function useSize<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => setW(Math.floor(entries[0].contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

export function Tooltip({ x, y, width, children }: { x: number; y: number; width: number; children: ReactNode }) {
  const left = Math.min(Math.max(8, x + 14), Math.max(8, width - 220));
  return (
    <div className="pointer-events-none absolute z-10 min-w-36 rounded-md border border-line-strong bg-[#141518]/95 px-2.5 py-1.5 text-[11px] shadow-xl" style={{ left, top: Math.max(0, y - 10) }}>
      {children}
    </div>
  );
}

function Legend({ items }: { items: Array<{ label: string; color: string; dashed?: boolean }> }) {
  if (items.length < 2) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-2">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5">
          <svg width="16" height="8" aria-hidden><line x1="0" x2="16" y1="4" y2="4" stroke={i.color} strokeWidth="2" strokeDasharray={i.dashed ? "3 2" : undefined} /></svg>
          {i.label}
        </span>
      ))}
    </div>
  );
}

const timeFmt = (t: number) => new Date(t).toISOString().slice(0, 10);

/* ------------------------------------------------------------------ line / band chart */
export interface LineSeries { id: string; label: string; points: Point[]; color?: string; dashed?: boolean }
export interface Band { id: string; label: string; lo: Point[]; hi: Point[]; color?: string; opacity?: number }

export function LineChart({ series, bands = [], height = 260, yFormat = (v: number) => d3.format(".3~s")(v), xType = "time",
  xFormat, markers = [], zero = false, yDomain }: {
  series: LineSeries[];
  bands?: Band[];
  height?: number;
  yFormat?: (v: number) => string;
  xType?: "time" | "linear";
  xFormat?: (v: number) => string;
  markers?: Array<{ x: number; label: string }>;
  zero?: boolean;
  yDomain?: [number, number];
}) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<{ px: number; py: number; i: number } | null>(null);
  const m = { top: 8, right: 16, bottom: 24, left: 56 };
  const iw = Math.max(10, width - m.left - m.right);
  const ih = height - m.top - m.bottom;
  const all = useMemo(() => [...series.flatMap((s) => s.points), ...bands.flatMap((b) => [...b.lo, ...b.hi])], [series, bands]);
  const fmtX = xFormat ?? (xType === "time" ? timeFmt : (v: number) => d3.format("~s")(v));
  const x = useMemo(() => {
    const ext = d3.extent(all, (p) => p[0]) as [number, number];
    return (xType === "time" ? d3.scaleUtc().domain(ext.map((v) => new Date(v)) as [Date, Date]) : d3.scaleLinear().domain(ext)).range([0, iw]);
  }, [all, iw, xType]);
  const y = useMemo(() => {
    let [lo, hi] = yDomain ?? (d3.extent(all, (p) => p[1]) as [number, number]);
    if (zero) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
    const pad = (hi - lo) * 0.06 || 1;
    return d3.scaleLinear().domain([lo - pad, hi + pad]).nice().range([ih, 0]);
  }, [all, ih, zero, yDomain]);
  if (!all.length) return <div ref={ref} style={{ height }} />;
  const xs = (v: number) => (x as d3.ScaleLinear<number, number>)(xType === "time" ? (new Date(v) as unknown as number) : v);
  const line = d3.line<Point>().x((p) => xs(p[0])).y((p) => y(p[1])).defined((p) => Number.isFinite(p[1]));
  const base = series[0]?.points ?? [];
  const bisect = d3.bisector<Point, number>((p) => p[0]).center;
  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const rect = (e.target as SVGRectElement).getBoundingClientRect();
    const px = e.clientX - rect.left;
    const xv = xType === "time" ? (x.invert(px) as Date).getTime() : (x.invert(px) as number);
    const i = bisect(base, xv);
    setHover({ px, py: e.clientY - rect.top, i });
  };
  const hp = hover ? base[hover.i] : undefined;
  return (
    <div ref={ref} className="relative w-full">
      <Legend items={[...series.map((s, i) => ({ label: s.label, color: s.color ?? SERIES[i % 8], dashed: s.dashed })), ...bands.map((b) => ({ label: b.label, color: b.color ?? SERIES[0] }))]} />
      {width > 0 ? (
        <svg width={width} height={height} role="img" aria-label={series.map((s) => s.label).join(", ")}>
          <g transform={`translate(${m.left},${m.top})`}>
            {y.ticks(5).map((t) => (
              <g key={t} transform={`translate(0,${y(t)})`}>
                <line x2={iw} stroke={GRID} />
                <text x={-8} dy="0.32em" textAnchor="end" fill={INK} fontSize={10} className="num">{yFormat(t)}</text>
              </g>
            ))}
            {(x.ticks(Math.max(2, Math.floor(iw / 110))) as Array<Date | number>).map((t) => {
              const v = t instanceof Date ? t.getTime() : t;
              return <text key={v} x={xs(v)} y={ih + 16} textAnchor="middle" fill={INK} fontSize={10} className="num">{fmtX(v)}</text>;
            })}
            <line y1={ih} y2={ih} x2={iw} stroke={AXIS} />
            {zero && y.domain()[0] < 0 && y.domain()[1] > 0 ? <line x2={iw} y1={y(0)} y2={y(0)} stroke={AXIS} strokeDasharray="2 3" /> : null}
            {bands.map((b, i) => {
              const area = d3.area<[Point, Point]>().x((p) => xs(p[0][0])).y0((p) => y(p[0][1])).y1((p) => y(p[1][1]));
              const pairs = b.lo.map((p, k) => [p, b.hi[k]] as [Point, Point]).filter((pq) => pq[1]);
              return <path key={b.id} d={area(pairs) ?? ""} fill={b.color ?? SERIES[i % 8]} opacity={b.opacity ?? 0.16} />;
            })}
            {markers.map((mk) => (
              <g key={`${mk.x}-${mk.label}`} transform={`translate(${xs(mk.x)},0)`}>
                <line y2={ih} stroke="#6b6f77" strokeDasharray="2 3" />
                <title>{mk.label}</title>
              </g>
            ))}
            {series.map((s, i) => (
              <path key={s.id} d={line(s.points) ?? ""} fill="none" stroke={s.color ?? SERIES[i % 8]} strokeWidth={2} strokeDasharray={s.dashed ? "4 3" : undefined} strokeLinejoin="round" />
            ))}
            {hp ? (
              <g>
                <line x1={xs(hp[0])} x2={xs(hp[0])} y2={ih} stroke="#a8b7cc" strokeOpacity={0.5} />
                {series.map((s, i) => {
                  const p = s.points[d3.bisector<Point, number>((q) => q[0]).center(s.points, hp[0])];
                  return p && Number.isFinite(p[1]) ? <circle key={s.id} cx={xs(p[0])} cy={y(p[1])} r={4} fill={s.color ?? SERIES[i % 8]} stroke="var(--chart-surface)" strokeWidth={2} /> : null;
                })}
              </g>
            ) : null}
            <rect width={iw} height={ih} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
          </g>
        </svg>
      ) : null}
      {hover && hp ? (
        <Tooltip x={hover.px + m.left} y={hover.py} width={width}>
          <p className="mb-1 font-mono text-ink-3">{fmtX(hp[0])}</p>
          {series.map((s, i) => {
            const p = s.points[d3.bisector<Point, number>((q) => q[0]).center(s.points, hp[0])];
            return (
              <p key={s.id} className="flex items-center justify-between gap-3 text-ink">
                <span className="inline-flex items-center gap-1.5"><span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color ?? SERIES[i % 8] }} />{s.label}</span>
                <span className="num">{p ? yFormat(p[1]) : "—"}</span>
              </p>
            );
          })}
        </Tooltip>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ histogram */
export function Histogram({ edges, counts, height = 200, xFormat = (v: number) => d3.format(".2~%")(v), color = SERIES[0], markers = [] }: {
  edges: number[]; counts: number[]; height?: number; xFormat?: (v: number) => string; color?: string; markers?: Array<{ x: number; label: string; color?: string }>;
}) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const m = { top: 8, right: 12, bottom: 24, left: 44 };
  const iw = Math.max(10, width - m.left - m.right);
  const ih = height - m.top - m.bottom;
  const x = d3.scaleLinear().domain([edges[0], edges[edges.length - 1]]).range([0, iw]);
  const y = d3.scaleLinear().domain([0, d3.max(counts) ?? 1]).nice().range([ih, 0]);
  return (
    <div ref={ref} className="relative w-full">
      {width > 0 ? (
        <svg width={width} height={height} role="img" aria-label="Distribution histogram">
          <g transform={`translate(${m.left},${m.top})`}>
            {y.ticks(4).map((t) => (
              <g key={t} transform={`translate(0,${y(t)})`}><line x2={iw} stroke={GRID} /><text x={-8} dy="0.32em" textAnchor="end" fill={INK} fontSize={10} className="num">{d3.format("~s")(t)}</text></g>
            ))}
            {counts.map((c, i) => {
              const x0 = x(edges[i]);
              const w = Math.max(1, x(edges[i + 1]) - x0 - 2);
              return <rect key={i} x={x0 + 1} y={y(c)} width={w} height={ih - y(c)} rx={2} fill={color} opacity={hover === null || hover === i ? 0.9 : 0.45} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />;
            })}
            {markers.map((mk) => (
              <g key={mk.label} transform={`translate(${x(mk.x)},0)`}>
                <line y2={ih} stroke={mk.color ?? "#ececec"} strokeDasharray="3 3" />
                <text y={10} x={4} fill="#ececec" fontSize={10}>{mk.label}</text>
              </g>
            ))}
            <line y1={ih} y2={ih} x2={iw} stroke={AXIS} />
            {x.ticks(6).map((t) => <text key={t} x={x(t)} y={ih + 16} textAnchor="middle" fill={INK} fontSize={10} className="num">{xFormat(t)}</text>)}
          </g>
        </svg>
      ) : null}
      {hover !== null ? (
        <Tooltip x={x(edges[hover]) + m.left} y={20} width={width}>
          <p className="num text-ink">{xFormat(edges[hover])} → {xFormat(edges[hover + 1])}</p>
          <p className="text-ink-2">count <span className="num text-ink">{counts[hover]}</span></p>
        </Tooltip>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ heatmap */
export function Heatmap({ rows, cols, values, mode = "diverging", domain, format = (v: number) => v.toFixed(2), cellLabels = false, height }: {
  rows: string[]; cols: string[]; values: Array<Array<number | null>>; mode?: "diverging" | "sequential"; domain?: [number, number];
  format?: (v: number) => string; cellLabels?: boolean; height?: number;
}) {
  const [ref, width] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<{ r: number; c: number } | null>(null);
  const m = { top: 4, right: 8, bottom: 28, left: 72 };
  const iw = Math.max(10, width - m.left - m.right);
  const cw = iw / Math.max(1, cols.length);
  const ch = height ? (height - m.top - m.bottom) / rows.length : Math.min(36, Math.max(14, cw));
  const ih = ch * rows.length;
  const flat = values.flat().filter((v): v is number => v !== null && Number.isFinite(v));
  const [lo, hi] = domain ?? [d3.min(flat) ?? 0, d3.max(flat) ?? 1];
  const color = mode === "diverging"
    ? d3.scaleDiverging<string>().domain([lo, 0, hi]).interpolator((t) => (t < 0.5 ? d3.interpolateRgb("#eb6263", "#2a3446")(t * 2) : d3.interpolateRgb("#2a3446", "#338ced")((t - 0.5) * 2)))
    : d3.scaleSequential<string>().domain([lo, hi]).interpolator(d3.interpolateRgb("#1e2a3a", "#9dc8f7"));
  const every = Math.ceil(cols.length / Math.max(1, Math.floor(iw / 28)));
  return (
    <div ref={ref} className="relative w-full">
      {width > 0 ? (
        <svg width={width} height={ih + m.top + m.bottom} role="img" aria-label="Heatmap">
          <g transform={`translate(${m.left},${m.top})`}>
            {values.map((row, r) => row.map((v, c) => (
              <rect key={`${r}-${c}`} x={c * cw + 1} y={r * ch + 1} width={Math.max(1, cw - 2)} height={Math.max(1, ch - 2)} rx={2}
                fill={v === null || !Number.isFinite(v) ? "#1c1e22" : color(v)} stroke={hover?.r === r && hover?.c === c ? "#ececec" : "none"}
                onMouseEnter={() => setHover({ r, c })} onMouseLeave={() => setHover(null)} />
            )))}
            {cellLabels && cw > 34 ? values.map((row, r) => row.map((v, c) => (v === null ? null : (
              <text key={`t${r}-${c}`} x={c * cw + cw / 2} y={r * ch + ch / 2} dy="0.32em" textAnchor="middle" fontSize={10} className="num pointer-events-none" fill="#ececec">{format(v)}</text>
            )))) : null}
            {rows.map((r, i) => <text key={r} x={-8} y={i * ch + ch / 2} dy="0.32em" textAnchor="end" fontSize={10} fill={INK}>{r}</text>)}
            {cols.map((c, i) => (i % every === 0 ? <text key={c} x={i * cw + cw / 2} y={ih + 14} textAnchor="middle" fontSize={10} fill={INK}>{c}</text> : null))}
          </g>
        </svg>
      ) : null}
      <div className="mt-1 flex items-center gap-2 text-[10px] text-ink-3">
        <span className="num">{format(lo)}</span>
        <div className="h-2 w-32 rounded" style={{ background: mode === "diverging" ? "linear-gradient(90deg,#eb6263,#2a3446,#338ced)" : "linear-gradient(90deg,#1e2a3a,#9dc8f7)" }} />
        <span className="num">{format(hi)}</span>
      </div>
      {hover ? (
        <Tooltip x={hover.c * cw + m.left} y={hover.r * ch} width={width}>
          <p className="text-ink">{rows[hover.r]} · {cols[hover.c]}</p>
          <p className="num text-ink-2">{values[hover.r][hover.c] === null ? "no data" : format(values[hover.r][hover.c] as number)}</p>
        </Tooltip>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ horizontal bars & tornado */
export function Bars({ data, format = (v: number) => d3.format(".3~s")(v), color = SERIES[0], height }: {
  data: Array<{ label: string; value: number; hint?: string }>; format?: (v: number) => string; color?: string; height?: number;
}) {
  const [ref, width] = useSize<HTMLDivElement>();
  const m = { left: 120, right: 56 };
  const bh = 22;
  const h = height ?? data.length * (bh + 6);
  const ext = d3.extent([0, ...data.map((d) => d.value)]) as [number, number];
  const x = d3.scaleLinear().domain(ext).nice().range([0, Math.max(10, width - m.left - m.right)]);
  return (
    <div ref={ref} className="w-full">
      {width > 0 ? (
        <svg width={width} height={h} role="img" aria-label="Bar chart">
          <g transform={`translate(${m.left},0)`}>
            <line x1={x(0)} x2={x(0)} y2={h} stroke={AXIS} />
            {data.map((d, i) => {
              const x0 = Math.min(x(0), x(d.value));
              return (
                <g key={d.label} transform={`translate(0,${i * (bh + 6)})`}>
                  <text x={-8} y={bh / 2} dy="0.32em" textAnchor="end" fontSize={11} fill={INK}>{d.label}</text>
                  <rect x={x0} width={Math.max(1, Math.abs(x(d.value) - x(0)))} height={bh} rx={3} fill={color}><title>{`${d.label}: ${format(d.value)}${d.hint ? ` — ${d.hint}` : ""}`}</title></rect>
                  <text x={Math.max(x(0), x(d.value)) + 6} y={bh / 2} dy="0.32em" fontSize={11} fill="#ececec" className="num">{format(d.value)}</text>
                </g>
              );
            })}
          </g>
        </svg>
      ) : null}
    </div>
  );
}

export function Tornado({ bars, baseline, format = (v: number) => d3.format(".2~%")(v) }: {
  bars: Array<{ label: string; low: number; high: number; lowLabel: string; highLabel: string }>; baseline: number; format?: (v: number) => string;
}) {
  const [ref, width] = useSize<HTMLDivElement>();
  const m = { left: 120, right: 70 };
  const bh = 26;
  const vals = [baseline, ...bars.flatMap((b) => [b.low, b.high])];
  const x = d3.scaleLinear().domain(d3.extent(vals) as [number, number]).nice().range([0, Math.max(10, width - m.left - m.right)]);
  const h = bars.length * (bh + 10) + 20;
  return (
    <div ref={ref} className="w-full">
      <Legend items={[{ label: "parameter at low value", color: SERIES[7] }, { label: "parameter at high value", color: SERIES[0] }]} />
      {width > 0 ? (
        <svg width={width} height={h} role="img" aria-label="Tornado sensitivity chart">
          <g transform={`translate(${m.left},4)`}>
            <line x1={x(baseline)} x2={x(baseline)} y2={h - 16} stroke="#ececec" strokeDasharray="3 3" />
            <text x={x(baseline)} y={h - 4} textAnchor="middle" fontSize={10} fill={INK}>baseline {format(baseline)}</text>
            {bars.map((b, i) => {
              const yy = i * (bh + 10);
              const seg = (v: number, c: string, label: string) => (
                <rect x={Math.min(x(baseline), x(v))} y={yy} width={Math.max(1, Math.abs(x(v) - x(baseline)) - 1)} height={bh} rx={3} fill={c} opacity={0.9}><title>{`${b.label} = ${label}: ${format(v)}`}</title></rect>
              );
              return (
                <g key={b.label}>
                  <text x={-8} y={yy + bh / 2} dy="0.32em" textAnchor="end" fontSize={11} fill={INK}>{b.label}</text>
                  {seg(b.low, SERIES[7], b.lowLabel)}
                  {seg(b.high, SERIES[0], b.highLabel)}
                  <text x={Math.max(x(b.low), x(b.high)) + 6} y={yy + bh / 2} dy="0.32em" fontSize={10} fill="#ececec" className="num">{format(b.high)}</text>
                </g>
              );
            })}
          </g>
        </svg>
      ) : null}
    </div>
  );
}
