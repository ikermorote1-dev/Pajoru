"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CandleChart, type ChartMarker } from "@/components/charts/CandleChart";
import { LineChart, SERIES } from "@/components/charts";
import { SeriesPicker } from "@/components/SeriesPicker";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Select, SignInPrompt, Skeleton, Stat, StatusBadge, Table } from "@/components/ui";
import { api } from "@/lib/api";
import { date, pct, price, signedPct } from "@/lib/format";
import { defaultSeries, useAuth, useSeries } from "@/lib/hooks";

/** A saved session (id set) or an ephemeral replay (id null: read scope, nothing stored). */
interface Session { id: string | null; name: string; series_ids: number[]; start: number; end: number; cursor: number; lookback: number; notes: Array<{ cursor: number; text: string }>; snapshots: Array<{ sha256: string; series_key: string }> }
interface FrameSeries { series_id: number; symbol: string; synthetic: boolean; resolution: string; bars: [number, number, number, number, number, number][]; indicators: { ewma_vol: number | null; return_24: number | null; drawdown: number | null; shock_z: number | null } | null }
interface FrameEvent { id: string; title: string; occurs_at: number; category: string; upcoming: boolean; scheduled: boolean; source_name: string; verification: string }
interface Frame { cursor: number; progress: number; series: FrameSeries[]; events: FrameEvent[] }

const HOUR = 3_600_000;
const SPEEDS = [1, 4, 12, 24, 72];

export default function TimeMachine() {
  const auth = useAuth();
  const series = useSeries();
  const items = useMemo(() => series.data ?? [], [series.data]);
  const [chosen, setSid] = useState<number | undefined>(undefined);
  const sid = chosen ?? defaultSeries(items)?.id;
  const current = items.find((s) => s.id === sid);
  const [startInput, setStart] = useState("");
  const [endInput, setEnd] = useState("");
  const end = endInput || (current?.last_ts ? new Date(current.last_ts).toISOString().slice(0, 10) : "");
  const start = startInput || (current?.last_ts ? new Date(current.last_ts - 75 * 86_400_000).toISOString().slice(0, 10) : "");
  const [session, setSession] = useState<Session | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(12);
  const [note, setNote] = useState("");

  const create = useMutation({
    mutationFn: async (): Promise<Session> => {
      const body = { name: `${current?.symbol} replay`, series_ids: [sid as number], start, end: `${end}T23:00:00Z`, lookback: 400 };
      if (auth.canResearch) return api.post<Session>("/timemachine/sessions", body);
      const s0 = Date.parse(`${start}T00:00:00Z`);
      const s1 = Date.parse(body.end);
      if (!(s1 > s0)) throw new Error("The end date must be after the start date.");
      return { id: null, name: body.name, series_ids: body.series_ids, start: s0, end: s1, cursor: s0, lookback: body.lookback, notes: [], snapshots: [] };
    },
    onSuccess: (s) => { setSession(s); setCursor(s.start + 200 * HOUR > s.end ? s.start : s.start + 200 * HOUR); setPlaying(false); },
  });
  const frame = useQuery({
    queryKey: ["frame", session?.id, cursor],
    queryFn: () => session!.id
      ? api.get<Frame>(`/timemachine/sessions/${session!.id}/frame`, { cursor: String(cursor) })
      : api.get<Frame>("/timemachine/frame", { series_ids: String(session!.series_ids[0]), start: String(session!.start), end: String(session!.end), cursor: String(cursor), lookback: String(session!.lookback) }),
    enabled: !!session && cursor !== null,
    placeholderData: (prev) => prev,
  });
  const step = useCallback((bars: number) => {
    if (!session) return;
    const next = Math.max(session.start, Math.min(session.end, (cursor ?? session.start) + bars * HOUR));
    setCursor(next);
    if (next >= session.end) setPlaying(false);
  }, [session, cursor]);
  const tick = useRef(step);
  useEffect(() => { tick.current = step; }, [step]);
  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => tick.current(speed), 500);
    return () => clearInterval(t);
  }, [playing, speed]);

  const addNote = useMutation({
    mutationFn: () => api.post<Session>(`/timemachine/sessions/${session!.id}/notes`, { cursor: String(cursor), text: note }),
    onSuccess: (s) => { setSession(s); setNote(""); },
  });

  const fs = frame.data?.series[0];
  const markers: ChartMarker[] = useMemo(() => (frame.data?.events ?? []).filter((e) => !e.upcoming).map((e) => ({ ts: e.occurs_at, text: e.title.slice(0, 18), color: "#9887ef", shape: "square", position: "aboveBar" })), [frame.data]);
  const volPath = useMemo(() => {
    if (!fs?.bars.length) return [];
    const out: [number, number][] = [];
    let v = 0;
    for (let i = 1; i < fs.bars.length; i++) {
      const r = Math.log(fs.bars[i][4] / fs.bars[i - 1][4]);
      v = i === 1 ? r * r : 0.94 * v + 0.06 * r * r;
      out.push([fs.bars[i][0], Math.sqrt(v * 8760)]);
    }
    return out;
  }, [fs]);

  if (series.isLoading) return <Skeleton h={400} />;
  if (series.isError) return <ErrorState error={series.error} />;
  if (!items.length) return <EmptyState title="No data to replay" />;

  return (
    <div>
      <PageHeader system="System 03 · Financial Time Machine" title="Replay history without knowing the future"
        lede="Frames are served through a point-in-time view: no bar after the cursor can be read, indicators are causal, and events appear only once they were knowable — scheduled events such as FOMC meetings show as upcoming, unscheduled ones only after they happened." />

      <Panel className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Series"><SeriesPicker items={items} value={sid} onChange={(v) => { setSid(v); setStart(""); setEnd(""); setSession(null); }} /></Field>
          <Field label="From"><Input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="To"><Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
          <Button variant="primary" onClick={() => create.mutate()} disabled={!sid || !start || !end || create.isPending || !auth.checked}>{create.isPending ? "Creating…" : auth.canResearch ? "Start replay session" : "Start replay"}</Button>
        </div>
        {create.isError ? <div className="mt-3"><ErrorState error={create.error} /></div> : null}
      </Panel>

      {!session ? (
        <EmptyState title={auth.canResearch ? "Create a replay session" : "Start a replay"} detail={auth.canResearch ? "Sessions are reproducible: they store the SHA-256 snapshot of the replayed data and your notes." : "Replays work without an account. Signed-in researchers can also save sessions with the SHA-256 snapshot of the replayed data and their notes."} />
      ) : (
        <>
          <Panel className="mb-4">
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => setCursor(session.start)} aria-label="Rewind to start">⏮</Button>
              <Button size="sm" onClick={() => step(-24)} aria-label="Back one day">−24h</Button>
              <Button size="sm" onClick={() => step(-1)} aria-label="Back one bar">−1</Button>
              <Button size="sm" variant="primary" onClick={() => setPlaying(!playing)}>{playing ? "Pause" : "Play"}</Button>
              <Button size="sm" onClick={() => step(1)} aria-label="Forward one bar">+1</Button>
              <Button size="sm" onClick={() => step(24)} aria-label="Forward one day">+24h</Button>
              <Select aria-label="Speed" value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>{SPEEDS.map((s) => <option key={s} value={s}>{s} bars / tick</option>)}</Select>
              <input aria-label="Cursor" type="range" min={session.start} max={session.end} step={HOUR} value={cursor ?? session.start}
                onChange={(e) => { setPlaying(false); setCursor(Number(e.target.value)); }} className="min-w-48 flex-1 accent-[#22d3ee]" />
              <span className="num text-xs text-ink">{date(cursor ?? session.start, true)}</span>
            </div>
            <p className="mt-2 font-mono text-[10px] text-ink-3">{session.id ? `session ${session.id} · data ${session.snapshots[0]?.sha256.slice(0, 16)}…` : "ephemeral replay · not saved (no notes, no stored data snapshot)"}</p>
          </Panel>

          {frame.isError ? <ErrorState error={frame.error} /> : !frame.data ? <Skeleton h={400} /> : (
            <>
              <Grid cols={4} className="mb-4">
                <Stat label="Price at cursor" status="observed" value={fs?.bars.length ? price(fs.bars[fs.bars.length - 1][4]) : "—"} hint={fs?.symbol} />
                <Stat label="EWMA volatility" status="calculated" value={pct(fs?.indicators?.ewma_vol)} hint="causal, λ = 0.94" />
                <Stat label="Trailing 24-bar return" status="calculated" value={signedPct(fs?.indicators?.return_24)} />
                <Stat label="Drawdown from window high" status="calculated" value={pct(fs?.indicators?.drawdown)} hint={fs?.indicators?.shock_z !== null && fs?.indicators?.shock_z !== undefined ? `last bar z = ${fs.indicators.shock_z.toFixed(1)}` : undefined} />
              </Grid>
              <Grid cols={3}>
                <Panel title="What was visible at the cursor" subtitle="Last 400 bars ≤ cursor; violet squares are documented events already known" className="lg:col-span-2">
                  <CandleChart rows={fs?.bars ?? []} markers={markers} height={380} />
                  <div className="mt-3"><LineChart height={160} yFormat={(v) => pct(v, 0)} series={[{ id: "v", label: "EWMA volatility (causal)", points: volPath, color: SERIES[2] }]} /></div>
                </Panel>
                <div className="space-y-4">
                  <Panel title="Events knowable at the cursor" subtitle="Point-in-time: known_at ≤ cursor">
                    {frame.data.events.length === 0 ? <p className="text-xs text-ink-3">No documented events in range.</p> : (
                      <ul className="max-h-72 space-y-2 overflow-y-auto pr-1">
                        {[...frame.data.events].reverse().slice(0, 30).map((e) => (
                          <li key={e.id} className="rounded-md border border-line bg-surface-2/60 px-2.5 py-2">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-medium text-ink">{e.title}</span>
                              {e.upcoming ? <span className="rounded border border-st-hypothesis/50 px-1 font-mono text-[9px] text-st-hypothesis uppercase">upcoming</span> : <StatusBadge status="observed" compact />}
                            </div>
                            <p className="mt-0.5 font-mono text-[10px] text-ink-3">{date(e.occurs_at, true)} · {e.category} · {e.verification}</p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </Panel>
                  <Panel title="Session notes" subtitle="Saved with the session for later review">
                    {session.id ? (
                      <>
                        <div className="flex gap-2"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What do you see here?" className="flex-1" aria-label="Note" /><Button size="sm" onClick={() => addNote.mutate()} disabled={!note || addNote.isPending}>Add</Button></div>
                        <Table dense head={["Cursor", "Note"]} rows={session.notes.map((n) => [date(n.cursor, true), n.text])} empty="No notes yet" />
                      </>
                    ) : <SignInPrompt what="saved sessions and notes" compact />}
                  </Panel>
                </div>
              </Grid>
              <div className="mt-4"><Notice>Indicators shown here use only bars at or before the cursor. Compare with Market DNA, where some estimates (GARCH, HMM smoothing) use the whole sample and are labelled non-causal.</Notice></div>
            </>
          )}
        </>
      )}
    </div>
  );
}
