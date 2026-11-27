"use client";

import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { LineChart, SERIES } from "@/components/charts";
import type { TwinEdge, TwinNode } from "@/components/charts/Network3D";
import { MultiSeriesPicker, familyOf } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, PageHeader, Panel, Provenance, Select, Skeleton, Stat, Table } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { date, num, pct } from "@/lib/format";
import { useSeries } from "@/lib/hooks";

const Network3D = dynamic(() => import("@/components/charts/Network3D").then((m) => m.Network3D), { ssr: false, loading: () => <Skeleton h={520} /> });

interface Frame { start: number; end: number; nodes: TwinNode[]; edges: TwinEdge[]; stats: { absorption_ratio: number; mean_correlation: number; mds_stress: number; clusters: number } }
interface Twin { labels: string[]; current: Frame; timeline?: Frame[]; timeline_meta?: { frames: number; window: number; mean_node_displacement: number } }

export default function MarketTwin() {
  const series = useSeries();
  const [family, setFamily] = useState<"real" | "synthetic">("real");
  const items = useMemo(() => series.data ?? [], [series.data]);
  const hasReal = items.some((s) => !s.synthetic);
  const fam = useMemo(() => familyOf(items, family === "synthetic" || !hasReal), [items, family, hasReal]);
  const [ids, setIds] = useState<number[]>([]);
  const picked = ids.length >= 3 ? ids : fam.slice(0, 12).map((s) => s.id);
  const [threshold, setThreshold] = useState(0.5);
  const [windowDays, setWindowDays] = useState(60);
  const [showAll, setShowAll] = useState(false);
  const [search, setSearch] = useState("");
  const [frameIdx, setFrameIdx] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);

  const twin = useQuery({
    queryKey: ["twin", picked, threshold, windowDays],
    queryFn: () => api.post<Result<Twin>>("/twin/network", { series_ids: picked, resolution: "1d", threshold, window: windowDays, step: Math.max(5, Math.floor(windowDays / 4)) }),
    enabled: picked.length >= 3,
  });
  const frames = useMemo(() => twin.data?.value.timeline ?? [], [twin.data]);
  const idx = frameIdx === null ? frames.length - 1 : Math.min(frameIdx, frames.length - 1);
  const frame: Frame | undefined = frames[idx] ?? twin.data?.value.current;

  useEffect(() => {
    if (!playing || frames.length < 2) return;
    const t = setInterval(() => setFrameIdx((i) => ((i ?? frames.length - 1) + 1) % frames.length), 700);
    return () => clearInterval(t);
  }, [playing, frames.length]);

  const absorption = useMemo(() => frames.map((f) => [f.end, f.stats.absorption_ratio] as [number, number]), [frames]);
  const meanCorr = useMemo(() => frames.map((f) => [f.end, f.stats.mean_correlation] as [number, number]), [frames]);

  if (series.isLoading) return <Skeleton h={500} />;
  if (series.isError) return <ErrorState error={series.error} />;
  if (fam.length < 3) return <EmptyState title="The Market Twin needs at least three series" detail="Load more assets with `nexus demo` or `nexus ingest`." />;

  return (
    <div>
      <PageHeader system="System 02 · Market Twin" title="The market as a living network"
        lede="Nodes are assets, edges are correlations of daily log returns. The minimum spanning tree (bright edges) shows the backbone; colours are hierarchical clusters. Each frame uses only its own rolling window and is Procrustes-aligned to the previous one."
        actions={hasReal ? <Select aria-label="Data family" value={family} onChange={(e) => { setFamily(e.target.value as "real" | "synthetic"); setIds([]); }}><option value="real">Real market data</option><option value="synthetic">Synthetic universe</option></Select> : null} />

      <Panel className="mb-4">
        <div className="flex flex-wrap items-end gap-4">
          <div className="min-w-0 flex-1"><p className="mb-1 text-[11px] font-medium tracking-wide text-ink-3 uppercase">Assets</p><MultiSeriesPicker items={fam} value={picked} onChange={setIds} max={40} /></div>
          <Field label="Edge threshold |corr|"><Input type="number" min={0} max={0.95} step={0.05} value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} className="w-24" /></Field>
          <Field label="Window (days)"><Select value={windowDays} onChange={(e) => { setWindowDays(Number(e.target.value)); setFrameIdx(null); }}>{[30, 60, 90, 180].map((d) => <option key={d} value={d}>{d}</option>)}</Select></Field>
          <Field label="Find node"><Input placeholder="e.g. ETH" value={search} onChange={(e) => setSearch(e.target.value)} className="w-28" /></Field>
          <label className="flex items-center gap-2 text-xs text-ink-2"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show all edges ≥ threshold</label>
        </div>
      </Panel>

      {twin.isLoading ? <Skeleton h={520} /> : twin.isError ? <ErrorState error={twin.error} onRetry={() => twin.refetch()} /> : frame ? (
        <>
          <Grid cols={4} className="mb-4">
            <Stat label="Absorption ratio" status="estimated" value={pct(frame.stats.absorption_ratio)} hint="variance share of top eigenvectors (systemic coupling)" />
            <Stat label="Mean correlation" status="estimated" value={num(frame.stats.mean_correlation, 2)} hint={`${frame.stats.clusters} clusters`} />
            <Stat label="3-D layout stress" value={num(frame.stats.mds_stress, 2)} hint="Kruskal stress of the projection; MST edges are exact" />
            <Stat label="Frame window ends" value={date(frame.end)} hint={`from ${date(frame.start)} · frame ${idx + 1} / ${Math.max(1, frames.length)}`} />
          </Grid>
          <Panel title="Correlation network" subtitle="Drag to orbit, scroll to zoom, hover a node for its statistics. Layout: classical MDS refined by SMACOF stress majorisation; distances are approximate (see stress)."
            actions={frames.length > 1 ? <Button size="sm" variant={playing ? "primary" : "secondary"} onClick={() => setPlaying(!playing)}>{playing ? "Pause" : "Play timeline"}</Button> : null}>
            <Network3D nodes={frame.nodes} edges={frame.edges} highlight={search} showAllEdges={showAll} />
            {frames.length > 1 ? (
              <div className="mt-3 flex items-center gap-3">
                <span className="font-mono text-[11px] text-ink-3">{date(frames[0].end)}</span>
                <input aria-label="Timeline" type="range" min={0} max={frames.length - 1} value={idx} onChange={(e) => { setPlaying(false); setFrameIdx(Number(e.target.value)); }} className="flex-1 accent-[#22d3ee]" />
                <span className="font-mono text-[11px] text-ink-3">{date(frames[frames.length - 1].end)}</span>
              </div>
            ) : null}
            {twin.data ? <Provenance result={twin.data} /> : null}
          </Panel>
          <Grid cols={2} className="mt-4">
            <Panel title="Systemic coupling through time" subtitle="Absorption ratio and mean pairwise correlation per frame">
              <LineChart yFormat={(v) => v.toFixed(2)} series={[{ id: "ar", label: "Absorption ratio", points: absorption, color: SERIES[0] }, { id: "mc", label: "Mean correlation", points: meanCorr, color: SERIES[1] }]} />
            </Panel>
            <Panel title="Node table" subtitle="Current frame">
              <Table dense head={["Asset", "Cluster", "Vol (ann.)", "Return", "Degree", "Centrality"]} rows={[...frame.nodes].sort((a, b) => b.centrality - a.centrality).map((n) => [
                <span key="l" className="font-mono text-ink">{n.label}</span>,
                <span key="c" className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: SERIES[(n.cluster - 1) % 8] }} />{n.cluster}</span>,
                pct(n.vol), pct(n.return), n.degree, num(n.centrality, 2),
              ])} />
            </Panel>
          </Grid>
        </>
      ) : null}
    </div>
  );
}
