"use client";

import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";

export type BarRow = [number, number, number, number, number, number];
export interface ChartMarker { ts: number; text: string; position?: "aboveBar" | "belowBar"; color?: string; shape?: "circle" | "arrowUp" | "arrowDown" | "square" }

/** OHLC candles + volume (TradingView Lightweight Charts, Apache-2.0; attribution logo kept on as the licence requires). */
export function CandleChart({ rows, markers = [], height = 360, fit = true }: { rows: BarRow[]; markers?: ChartMarker[]; height?: number; fit?: boolean }) {
  const el = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const markerRef = useRef<ReturnType<typeof createSeriesMarkers<Time>> | null>(null);

  useEffect(() => {
    if (!el.current) return;
    const chart = createChart(el.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: "#0d1015" }, textColor: "#9aa4b0", fontFamily: "system-ui, -apple-system, \"Segoe UI\", Roboto, sans-serif", fontSize: 11, attributionLogo: true },
      grid: { vertLines: { color: "#161b22" }, horzLines: { color: "#161b22" } },
      rightPriceScale: { borderColor: "#2c3440" },
      timeScale: { borderColor: "#2c3440", timeVisible: true, secondsVisible: false },
      crosshair: { vertLine: { color: "#6b6f77", labelBackgroundColor: "#1a1f27" }, horzLine: { color: "#6b6f77", labelBackgroundColor: "#1a1f27" } },
      autoSize: true,
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#00a888", downColor: "#eb6263", borderVisible: false, wickUpColor: "#00a888", wickDownColor: "#eb6263",
    });
    const volume = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "", color: "#2c3440" });
    chart.priceScale("").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = volume;
    markerRef.current = createSeriesMarkers(candles, []);
    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [height]);

  useEffect(() => {
    if (!candleRef.current || !volRef.current) return;
    // Precision follows the price level: 61,234 not 61234.00; 0.004712 not 0.00.
    const last = rows.length ? Math.abs(rows[rows.length - 1][4]) : 1;
    const precision = last >= 1000 ? 0 : last >= 1 ? 2 : last >= 0.01 ? 4 : 6;
    candleRef.current.applyOptions({ priceFormat: { type: "price", precision, minMove: 10 ** -precision } });
    candleRef.current.setData(rows.map((r) => ({ time: Math.floor(r[0] / 1000) as UTCTimestamp, open: r[1], high: r[2], low: r[3], close: r[4] })));
    volRef.current.setData(rows.map((r) => ({ time: Math.floor(r[0] / 1000) as UTCTimestamp, value: r[5], color: r[4] >= r[1] ? "rgba(0,168,136,0.35)" : "rgba(235,98,99,0.35)" })));
    if (fit) chartRef.current?.timeScale().fitContent();
  }, [rows, fit]);

  useEffect(() => {
    if (!markerRef.current) return;
    const ms: SeriesMarker<Time>[] = [...markers]
      .sort((a, b) => a.ts - b.ts)
      .map((mk) => ({ time: Math.floor(mk.ts / 1000) as UTCTimestamp, position: mk.position ?? "aboveBar", color: mk.color ?? "#fbb315", shape: mk.shape ?? "circle", text: mk.text }));
    markerRef.current.setMarkers(ms);
  }, [markers, rows]);

  return <div ref={el} className="w-full overflow-hidden rounded-md border border-line" style={{ height }} />;
}
