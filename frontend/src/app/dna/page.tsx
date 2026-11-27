"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { CandleChart, type ChartMarker } from "@/components/charts/CandleChart";
import { Heatmap, LineChart, SERIES, type Point } from "@/components/charts";
import { SeriesPicker, MultiSeriesPicker, familyOf } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Grid, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, StatusBadge, Table, Tabs } from "@/components/ui";
import { api, type Result, type Series } from "@/lib/api";
import { date, num, pct, signedPct } from "@/lib/format";
import { defaultSeries, usePersistentState, useSeries } from "@/lib/hooks";

type Vol = { annualised: Record<string, number>; rolling_annualised: Record<string, Point[]>; ewma_annualised: Point[]; n_returns: number; window_bars: number };
type Garch = { alpha: number; beta: number; persistence: number; half_life_bars: number | null; long_run_vol_annualised: number | null; converged: boolean; conditional_vol_annualised: Point[]; standard_errors: Record<string, number | null>; ljung_box_squared_std_residuals: { p_value: number } };
type Regimes = { states: Array<{ label: string; vol_annualised: number; occupancy: number; expected_duration_bars: number }>; segments: Array<{ start: number; end: number; label: string }>; filtered_turbulent_probability: Point[]; current: { filtered_probabilities: Record<string, number> }; bic: number; ground_truth_check?: { accuracy: number } };
type Anom = { return_shocks: Array<{ ts: number; score: number; value: number; detail: string }>; volume_spikes: Array<{ ts: number; score: number; detail: string }>; variance_breaks: Array<{ ts: number; value: number; detail: string }>; counts: Record<string, number>; ground_truth_check?: { return_shocks: { precision: number; recall: number }; volume_spikes: { precision: number; recall: number } } };
type Season = { hours: Array<{ hour: number; mean_abs_return: number; se_abs_return: number }>; heatmap: Array<Array<number | null>>; kruskal_p: number; peak_hour: number; trough_hour: number; peak_to_trough: number };
type Finger = { features: Record<string, number>; descriptions: Record<string, string> };
type Corr = { labels: string[]; matrix: number[][]; n_observations: number; ledoit_wolf: { shrinkage: number } };

const RANGES = [
  { id: "90", label: "90 days", days: 90 },
  { id: "180", label: "180 days", days: 180 },
  { id: "365", label: "1 year", days: 365 },
  { id: "all", label: "All history", days: 0 },
];

function useAnalysis<T>(key: string, sid: number | undefined, path: string, query: Record<string, string | number | undefined>) {
  return useQuery({
    queryKey: ["dna", key, sid, query],
    queryFn: () => api.get<Result<T>>(path, query),
    enabled: sid !== undefined,
    staleTime: 5 * 60_000,
  });
}

export default function MarketDNA() {
  const series = useSeries();
  const [stored, setSid] = usePersistentState<number | undefined>("dna.series", undefined);
  const [range, setRange] = usePersistentState("dna.range", "365");
  const [tab, setTab] = useState<"behaviour" | "regimes" | "anomalies" | "correlation">("behaviour");
  const items = useMemo(() => series.data ?? [], [series.data]);
  const sid = stored !== undefined && items.some((s) => s.id === stored) ? stored : defaultSeries(items)?.id;
  const current = items.find((s) => s.id === sid);
  const days = RANGES.find((r) => r.id === range)?.days ?? 365;
  const start = current?.last_ts && days ? new Date(current.last_ts - days * 86_400_000).toISOString() : undefined;
  const q = { start };
  const bars = useQuery({
    queryKey: ["bars", sid, start],
    // ~1 candle per pixel: longer windows are aggregated server-side (true OHLC ranges, not point selection).
    queryFn: () => api.get<{ rows: [number, number, number, number, number, number][]; resolution: string; downsampled: boolean }>(`/series/${sid}/bars`, { start, max_points: 1000 }),
    enabled: sid !== undefined,
  });
  const vol = useAnalysis<Vol>("vol", sid, `/dna/${sid}/volatility`, { ...q, window: 168 });
  const garch = useAnalysis<Garch>("garch", sid, `/dna/${sid}/garch`, q);
  const regimes = useAnalysis<Regimes>("regimes", sid, `/dna/${sid}/regimes`, { ...q, states: 2, resolution: days === 0 || days > 200 ? "4h" : undefined });
  const anomalies = useAnalysis<Anom>("anom", sid, `/dna/${sid}/anomalies`, q);
  const season = useAnalysis<Season>("season", sid, `/dna/${sid}/seasonality`, q);
  const finger = useAnalysis<Finger>("finger", sid, `/dna/${sid}/fingerprint`, q);

  const markers: ChartMarker[] = useMemo(() => (anomalies.data?.value.return_shocks ?? []).slice(0, 25).map((a) => ({
    ts: a.ts, text: `${a.score.toFixed(0)}σ`, position: a.value < 0 ? "belowBar" : "aboveBar", color: a.value < 0 ? "#eb6263" : "#00a888", shape: a.value < 0 ? "arrowDown" : "arrowUp",
  })), [anomalies.data]);

  if (series.isLoading) return <Skeleton h={400} />;
  if (series.isError) return <ErrorState error={series.error} />;
  if (!items.length) return <EmptyState title="No data yet" detail="Run `nexus demo` (synthetic universe) or `nexus demo --real` (Binance archive, SHA-256 verified) to load series." />;

  return (
    <div>
      <PageHeader system="System 01 · Market DNA" title="How does this market behave?"
        lede="Volatility estimators, clustering, hidden regimes, statistical anomalies, seasonality and a behavioural fingerprint — each with its method, data snapshot and limitations."
        actions={<>
          <SeriesPicker items={items} value={sid} onChange={setSid} />
          <Select aria-label="Window" value={range} onChange={(e) => setRange(e.target.value)}>{RANGES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</Select>
        </>} />

      <Grid cols={4} className="mb-4">
        <Stat label="Volatility (Yang–Zhang)" status="calculated" value={vol.data ? pct(vol.data.value.annualised.yang_zhang) : "…"} hint={vol.data ? `close-to-close ${pct(vol.data.value.annualised.close_to_close)} · annualised 24/7` : undefined} />
        <Stat label="GARCH persistence" status="estimated" value={garch.data ? num(garch.data.value.persistence, 3) : "…"} hint={garch.data?.value.half_life_bars ? `shock half-life ${num(garch.data.value.half_life_bars, 1)} bars` : undefined} />
        <Stat label="P(turbulent regime)" status="estimated" value={regimes.data ? pct(regimes.data.value.current.filtered_probabilities.turbulent ?? 0) : "…"} hint="filtered probability at the last bar" />
        <Stat label="Return shocks |z| ≥ 5" status="calculated" value={anomalies.data ? anomalies.data.value.counts.return_shocks : "…"} hint={anomalies.data ? `${anomalies.data.value.counts.volume_spikes} volume spikes · ${anomalies.data.value.counts.variance_breaks} variance breaks` : undefined} />
      </Grid>

      <Panel title="Price and detected shocks" subtitle={`Observed OHLCV${bars.data?.downsampled ? ` aggregated to ${bars.data.resolution} candles for display` : ""}; arrows mark causal return shocks (z vs the prior bar's EWMA forecast)`} actions={<StatusBadge status="observed" />} className="mb-4">
        {bars.isLoading ? <Skeleton h={360} /> : bars.isError ? <ErrorState error={bars.error} /> : <CandleChart rows={bars.data?.rows ?? []} markers={markers} />}
      </Panel>

      <div className="mb-4"><Tabs value={tab} onChange={setTab} tabs={[{ id: "behaviour", label: "Volatility & seasonality" }, { id: "regimes", label: "Regimes" }, { id: "anomalies", label: "Anomalies" }, { id: "correlation", label: "Correlation" }]} /></div>

      {tab === "behaviour" ? (
        <Grid cols={2}>
          <Panel title="Rolling volatility (168-bar, annualised)" subtitle="Range-based estimators are more efficient; all assume a diffusion within each bar">
            {vol.isLoading ? <Skeleton /> : vol.isError ? <ErrorState error={vol.error} /> : vol.data ? (
              <>
                <LineChart yFormat={(v) => pct(v, 0)} series={[
                  { id: "c2c", label: "Close-to-close", points: vol.data.value.rolling_annualised.close_to_close },
                  { id: "park", label: "Parkinson", points: vol.data.value.rolling_annualised.parkinson },
                  { id: "ewma", label: "EWMA λ = 0.94", points: vol.data.value.ewma_annualised, dashed: true },
                ]} />
                <Provenance result={vol.data} />
              </>
            ) : null}
          </Panel>
          <Panel title="GARCH(1,1) conditional volatility" subtitle="In-sample fit; shows how shocks decay">
            {garch.isLoading ? <Skeleton /> : garch.isError ? <ErrorState error={garch.error} /> : garch.data ? (
              <>
                <LineChart yFormat={(v) => pct(v, 0)} series={[{ id: "cv", label: "Conditional volatility", points: garch.data.value.conditional_vol_annualised, color: SERIES[2] }]} />
                <div className="mt-2 grid grid-cols-3 gap-2 text-xs text-ink-2">
                  <span>α <span className="num text-ink">{num(garch.data.value.alpha, 3)}</span> ± {num(garch.data.value.standard_errors.alpha ?? NaN, 3)}</span>
                  <span>β <span className="num text-ink">{num(garch.data.value.beta, 3)}</span> ± {num(garch.data.value.standard_errors.beta ?? NaN, 3)}</span>
                  <span>Ljung–Box p <span className="num text-ink">{num(garch.data.value.ljung_box_squared_std_residuals.p_value, 3)}</span></span>
                </div>
                <Provenance result={garch.data} />
              </>
            ) : null}
          </Panel>
          <Panel title="Time of day × weekday (mean |return| vs average)" subtitle="UTC; Kruskal–Wallis test of equal distributions across hours">
            {season.isLoading ? <Skeleton /> : season.isError ? <ErrorState error={season.error} /> : season.data ? (
              <>
                <Heatmap mode="sequential" rows={["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]} cols={Array.from({ length: 24 }, (_, h) => `${h}`)} values={season.data.value.heatmap} format={(v) => `${v.toFixed(2)}×`} />
                <p className="mt-2 text-xs text-ink-2">Peak hour <span className="num text-ink">{season.data.value.peak_hour}:00</span>, trough <span className="num text-ink">{season.data.value.trough_hour}:00</span>, ratio <span className="num text-ink">{num(season.data.value.peak_to_trough, 2)}×</span>, Kruskal–Wallis p <span className="num text-ink">{season.data.value.kruskal_p.toExponential(1)}</span></p>
                <Provenance result={season.data} />
              </>
            ) : null}
          </Panel>
          <Panel title="Behaviour fingerprint" subtitle="Interpretable statistics of the selected window">
            {finger.isLoading ? <Skeleton /> : finger.isError ? <ErrorState error={finger.error} /> : finger.data ? (
              <>
                <Table dense head={["Feature", "Value", "Meaning"]} rows={Object.entries(finger.data.value.features).map(([k, v]) => [
                  <span key="k" className="font-mono text-ink">{k}</span>, <span key="v" className="num text-ink">{num(v, 3)}</span>, <span key="d" className="text-xs">{finger.data.value.descriptions[k]}</span>,
                ])} />
                <Provenance result={finger.data} />
              </>
            ) : null}
          </Panel>
        </Grid>
      ) : null}

      {tab === "regimes" ? <RegimesView q={regimes} /> : null}
      {tab === "anomalies" ? <AnomalyView q={anomalies} /> : null}
      {tab === "correlation" ? <CorrelationView items={items} synthetic={current?.synthetic ?? false} start={start} /> : null}
    </div>
  );
}

type Q<T> = { isLoading: boolean; isError: boolean; error: unknown; data?: Result<T> };

function RegimesView({ q }: { q: Q<Regimes> }) {
  if (q.isLoading) return <Skeleton h={300} />;
  if (q.isError) return <ErrorState error={q.error} />;
  if (!q.data) return null;
  const v = q.data.value;
  return (
    <Grid cols={2}>
      <Panel title="Filtered probability of the turbulent state" subtitle="Uses data up to each bar given the fitted (in-sample) parameters">
        <LineChart yDomain={[0, 1]} yFormat={(x) => pct(x, 0)} series={[{ id: "p", label: "P(turbulent)", points: v.filtered_turbulent_probability, color: SERIES[4] }]} />
        <Provenance result={q.data} />
      </Panel>
      <Panel title="Regime states" subtitle={`Two-state Gaussian HMM · BIC ${num(v.bic, 0)}`}>
        <Table head={["State", "Volatility", "Occupancy", "Expected duration"]} rows={v.states.map((s) => [s.label, pct(s.vol_annualised), pct(s.occupancy), `${num(s.expected_duration_bars, 0)} bars`])} />
        {v.ground_truth_check ? <div className="mt-3"><Notice>Synthetic series: the Viterbi path agrees with the generator&apos;s true regimes on <strong>{pct(v.ground_truth_check.accuracy)}</strong> of bars.</Notice></div> : null}
        <p className="mt-3 text-xs text-ink-3">{v.segments.length} regime segments. Regimes are statistical states, not economic explanations.</p>
      </Panel>
    </Grid>
  );
}

function AnomalyView({ q }: { q: Q<Anom> }) {
  if (q.isLoading) return <Skeleton h={300} />;
  if (q.isError) return <ErrorState error={q.error} />;
  if (!q.data) return null;
  const v = q.data.value;
  return (
    <Grid cols={2}>
      <Panel title="Largest return shocks" subtitle="Cause: unknown unless a documented event matches (see Event Intelligence)">
        <Table dense head={["Time (UTC)", "Return", "Score", "Detail"]} rows={v.return_shocks.slice(0, 15).map((a) => [date(a.ts, true), <span key="r" className={a.value < 0 ? "text-[#eb6263]" : "text-[#00a888]"}>{signedPct(a.value, 2)}</span>, `${a.score.toFixed(1)}σ`, <span key="d" className="text-xs">{a.detail}</span>])} />
        <Provenance result={q.data} />
      </Panel>
      <Panel title="Volume spikes and variance breaks">
        {v.ground_truth_check ? (
          <div className="mb-3 grid grid-cols-2 gap-2">
            <Stat label="Shock recall vs ground truth" value={pct(v.ground_truth_check.return_shocks.recall)} hint={`precision ${pct(v.ground_truth_check.return_shocks.precision)}`} />
            <Stat label="Volume-spike recall" value={pct(v.ground_truth_check.volume_spikes.recall)} hint={`precision ${pct(v.ground_truth_check.volume_spikes.precision)}`} />
          </div>
        ) : null}
        <Table dense head={["Time (UTC)", "Kind", "Detail"]} rows={[
          ...v.variance_breaks.map((b) => [date(b.ts, true), "variance break", <span key="d" className="text-xs">{b.detail}</span>]),
          ...v.volume_spikes.slice(0, 10).map((b) => [date(b.ts, true), "volume spike", <span key="d" className="text-xs">{b.detail}</span>]),
        ]} />
      </Panel>
    </Grid>
  );
}

function CorrelationView({ items, synthetic, start }: { items: Series[]; synthetic: boolean; start?: string }) {
  const family = useMemo(() => familyOf(items, synthetic), [items, synthetic]);
  const [ids, setIds] = useState<number[]>([]);
  const picked = ids.length >= 2 ? ids : family.slice(0, 8).map((s) => s.id);
  const [method, setMethod] = useState("pearson");
  const corr = useQuery({
    queryKey: ["corr", picked, method, start],
    queryFn: () => api.post<Result<Corr>>("/dna/correlation", { series_ids: picked, method, start, resolution: "1d" }),
    enabled: picked.length >= 2,
  });
  return (
    <Panel title="Correlation matrix (daily log returns)" subtitle="Real and synthetic series are never mixed; Ledoit–Wolf shrinkage reported"
      actions={<Select aria-label="Method" value={method} onChange={(e) => setMethod(e.target.value)}><option value="pearson">Pearson</option><option value="spearman">Spearman</option></Select>}>
      <div className="mb-3 flex flex-wrap items-center gap-3"><MultiSeriesPicker items={family} value={picked} onChange={setIds} /><Button size="sm" variant="ghost" onClick={() => setIds([])}>Reset</Button></div>
      {picked.length < 2 ? <EmptyState title="Select at least two series" /> : corr.isLoading ? <Skeleton h={320} /> : corr.isError ? <ErrorState error={corr.error} /> : corr.data ? (
        <>
          <Heatmap rows={corr.data.value.labels} cols={corr.data.value.labels} values={corr.data.value.matrix} domain={[-1, 1]} cellLabels format={(v) => v.toFixed(2)} />
          <p className="mt-2 text-xs text-ink-2">{corr.data.value.n_observations} common daily observations · Ledoit–Wolf shrinkage <span className="num text-ink">{num(corr.data.value.ledoit_wolf.shrinkage, 3)}</span></p>
          <Provenance result={corr.data} />
        </>
      ) : null}
    </Panel>
  );
}
