"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Bars } from "@/components/charts";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Select, SignInPrompt, Skeleton, StatusBadge, StatusPill, Table, TextArea } from "@/components/ui";
import { api, type EpistemicStatus, waitForJob } from "@/lib/api";
import { ago, num, shortHash } from "@/lib/format";
import { useAuth } from "@/lib/hooks";

interface Row { id: string; title: string; kind: string; version: number; score: number; rank: number; components: Record<string, number> }
interface Pub { id: string; title: string; abstract: string; limitations: string; kind: string; version: number; status: EpistemicStatus; created_at: number; manifest_hash: string; result_hash: string | null; quality: { score: number; components: Record<string, number> }; verifications: Array<{ id: string; status: string; requested_by: string | null; created_at: number; details: Record<string, unknown> }>; reviews: number }
interface Exp { id: string; name: string; kind: string; version: number; status: string }

export default function ResearchNetwork() {
  const qc = useQueryClient();
  const board = useQuery({ queryKey: ["leaderboard"], queryFn: () => api.get<{ items: Row[]; weights: Record<string, number>; review_checklist: string[]; note: string }>("/network/leaderboard") });
  const [selected, setSelected] = useState<string | null>(null);
  const activeId = selected ?? board.data?.items[0]?.id ?? null;
  const pub = useQuery({ queryKey: ["publication", activeId], queryFn: () => api.get<Pub>(`/network/publications/${activeId}`), enabled: !!activeId });
  const auth = useAuth();
  const mine = useQuery({ queryKey: ["experiments"], queryFn: async () => (await api.get<{ items: Exp[] }>("/quant/experiments")).items, retry: false, enabled: auth.signedIn });
  const [expId, setExpId] = useState("");
  const [title, setTitle] = useState("");
  const [abstract, setAbstract] = useState("");
  const [limits, setLimits] = useState("");
  const publish = useMutation({ mutationFn: () => api.post<Pub>("/network/publications", { experiment_id: expId, title, abstract, limitations: limits }), onSuccess: (p) => { setSelected(p.id); qc.invalidateQueries({ queryKey: ["leaderboard"] }); } });
  const verify = useMutation({
    mutationFn: async () => {
      const ref = await api.post<{ job_id: string }>(`/network/publications/${activeId}/verify`);
      await waitForJob(ref.job_id);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["publication", activeId] }); qc.invalidateQueries({ queryKey: ["leaderboard"] }); },
  });
  const [checks, setChecks] = useState<Record<string, boolean>>({});
  const [comment, setComment] = useState("");
  const review = useMutation({ mutationFn: () => api.post(`/network/publications/${activeId}/reviews`, { checklist: checks, comment }), onSuccess: () => { setChecks({}); setComment(""); qc.invalidateQueries({ queryKey: ["publication", activeId] }); qc.invalidateQueries({ queryKey: ["leaderboard"] }); } });
  const fork = useMutation({ mutationFn: () => api.post<{ id: string }>(`/network/publications/${activeId}/fork`) });
  const p = pub.data;
  return (
    <div>
      <PageHeader system="System 12 · Nexus Research Network" title="Research that anyone can re-run"
        lede="Publications freeze the experiment manifest — spec, input-data hashes, engine versions. Anyone can fork or verify them; verification re-executes the manifest and compares result hashes. The leaderboard ranks research quality and deliberately ignores returns." />
      {board.data ? <Notice>{board.data.note}</Notice> : null}
      <Grid cols={3} className="mt-4">
        <Panel title="Quality leaderboard" className="lg:col-span-1">
          {board.isLoading ? <Skeleton h={200} /> : board.isError ? <ErrorState error={board.error} /> : !board.data?.items.length ? <EmptyState title="No publications yet" /> : (
            <ul className="space-y-1.5">
              {board.data.items.map((r) => (
                <li key={r.id}><button type="button" onClick={() => setSelected(r.id)} className={`flex w-full items-center gap-3 rounded-md border px-2.5 py-2 text-left ${r.id === activeId ? "border-accent/50 bg-accent/5" : "border-line hover:border-line-strong"}`}>
                  <span className="font-mono text-xs text-ink-3">#{r.rank}</span>
                  <span className="min-w-0 flex-1"><span className="line-clamp-1 text-xs text-ink">{r.title}</span><span className="font-mono text-[10px] text-ink-3">{r.kind} · v{r.version}</span></span>
                  <span className="num text-sm text-accent-strong">{num(r.score, 1)}</span>
                </button></li>
              ))}
            </ul>
          )}
        </Panel>
        <div className="space-y-4 lg:col-span-2">
          {pub.isLoading ? <Skeleton h={240} /> : p ? (
            <Panel title={p.title} subtitle={`${p.kind} · version ${p.version} · ${ago(p.created_at)}`} actions={<StatusBadge status={p.status} />}>
              <p className="text-sm leading-relaxed text-ink-2">{p.abstract}</p>
              {p.limitations ? <p className="mt-2 text-xs text-ink-3"><strong className="text-ink-2">Limitations:</strong> {p.limitations}</p> : null}
              <p className="mt-2 font-mono text-[10px] text-ink-3">manifest {shortHash(p.manifest_hash, 16)} · result {shortHash(p.result_hash, 16)}</p>
              <Grid cols={2} className="mt-3">
                <div><p className="mb-1 text-[11px] tracking-wide text-ink-3 uppercase">Quality components (score {num(p.quality.score, 1)})</p>
                  <Bars data={Object.entries(p.quality.components).map(([k, v]) => ({ label: k.replace(/_/g, " "), value: v }))} format={(v) => v.toFixed(2)} />
                </div>
                <div>
                  <p className="mb-1 text-[11px] tracking-wide text-ink-3 uppercase">Verifications</p>
                  <Table dense head={["Status", "By", "When"]} rows={p.verifications.map((v) => [<StatusPill key="s" tone={v.status === "reproduced" ? "good" : v.status === "queued" ? "neutral" : "warning"}>{v.status}</StatusPill>, <span key="b" className="font-mono text-[10px]">{v.requested_by?.slice(-8) ?? "—"}</span>, ago(v.created_at)])} empty="Not verified yet" />
                  <div className="mt-2 flex flex-wrap gap-2">
                    <Button size="sm" variant="primary" onClick={() => verify.mutate()} disabled={verify.isPending}>{verify.isPending ? "Re-running manifest…" : "Verify reproducibility"}</Button>
                    <Button size="sm" onClick={() => fork.mutate()} disabled={fork.isPending}>Fork into my lab</Button>
                  </div>
                  {fork.data ? <p className="mt-1 text-[11px] text-good">✓ Forked as {fork.data.id} — open the Quant Laboratory.</p> : null}
                  {verify.isError ? <ErrorState error={verify.error} /> : null}
                  {fork.isError ? <ErrorState error={fork.error} /> : null}
                </div>
              </Grid>
            </Panel>
          ) : <EmptyState title="Select a publication" />}
          {p ? (
            <Panel title="Structured review" subtitle={`${p.reviews} reviews · authors cannot review their own work`}>
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {(board.data?.review_checklist ?? []).map((c) => <label key={c} className="flex items-center gap-2 text-xs text-ink-2"><input type="checkbox" checked={!!checks[c]} onChange={(e) => setChecks({ ...checks, [c]: e.target.checked })} />{c.replace(/_/g, " ")}</label>)}
              </div>
              <TextArea value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Comments for the author" className="mt-2 min-h-16 w-full" />
              <Button size="sm" className="mt-2" onClick={() => review.mutate()} disabled={review.isPending}>Submit review</Button>
              {review.isError ? <ErrorState error={review.error} /> : null}
            </Panel>
          ) : null}
          <Panel title="Publish your research" subtitle="Only finished experiments or saved simulations can be published">
            {auth.checked && !auth.canResearch ? <div className="mb-3"><SignInPrompt what="your experiments and publish them" compact /></div> : null}
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Field label="Experiment"><Select value={expId} onChange={(e) => setExpId(e.target.value)}><option value="">Select…</option>{(mine.data ?? []).filter((e) => e.status === "succeeded").map((e) => <option key={e.id} value={e.id}>{e.name} v{e.version}</option>)}</Select></Field>
              <Field label="Title"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
              <div className="md:col-span-2"><Field label="Abstract (≥ 20 characters)"><TextArea value={abstract} onChange={(e) => setAbstract(e.target.value)} className="min-h-16" /></Field></div>
              <div className="md:col-span-2"><Field label="Limitations (scored: be specific)"><TextArea value={limits} onChange={(e) => setLimits(e.target.value)} className="min-h-16" /></Field></div>
            </div>
            <Button variant="primary" className="mt-2" onClick={() => publish.mutate()} disabled={!expId || title.length < 5 || abstract.length < 20 || publish.isPending}>Publish</Button>
            {publish.isError ? <ErrorState error={publish.error} /> : null}
          </Panel>
        </div>
      </Grid>
    </div>
  );
}
