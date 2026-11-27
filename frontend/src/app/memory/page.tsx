"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button, EmptyState, ErrorState, Field, Grid, Input, PageHeader, Panel, Select, SignInPrompt, Skeleton, StatusBadge, StatusPill, Table, Tag, TextArea } from "@/components/ui";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useAuth } from "@/lib/hooks";

interface Item { id: string; kind: string; title: string; body: string; tags: string[]; links: Array<Record<string, unknown>>; bookmarked: boolean; updated_at: number; score?: number; bm25?: number; semantic?: number }
interface Hyp { id: string; title: string; status: string; current_version: number; versions: Array<{ version: number; statement: string; status: string; evidence: Array<Record<string, unknown>>; created_at: number }> }

const NEXT: Record<string, string[]> = { proposed: ["testing", "rejected"], testing: ["supported", "rejected", "inconclusive"], supported: ["testing"], rejected: ["testing"], inconclusive: ["testing"] };

export default function MarketMemory() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [submitted, setSubmitted] = useState("");
  const auth = useAuth();
  const search = useQuery({ queryKey: ["mem-search", submitted], queryFn: () => api.get<{ items: Item[] }>("/memory/search", { q: submitted }), enabled: submitted.length > 0 && auth.signedIn });
  const recent = useQuery({ queryKey: ["mem-items"], queryFn: () => api.get<{ items: Item[] }>("/memory/items", { limit: 50 }), enabled: auth.signedIn });
  const hyps = useQuery({ queryKey: ["hypotheses"], queryFn: () => api.get<{ items: Hyp[] }>("/memory/hypotheses"), enabled: auth.signedIn });
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const note = useMutation({ mutationFn: () => api.post("/memory/items", { title, body, tags: [], kind: "note" }), onSuccess: () => { setTitle(""); setBody(""); qc.invalidateQueries({ queryKey: ["mem-items"] }); } });
  const [hTitle, setHTitle] = useState("");
  const [hStmt, setHStmt] = useState("");
  const createH = useMutation({ mutationFn: () => api.post("/memory/hypotheses", { title: hTitle, statement: hStmt }), onSuccess: () => { setHTitle(""); setHStmt(""); qc.invalidateQueries({ queryKey: ["hypotheses"] }); } });
  const revise = useMutation({
    mutationFn: ({ id, status, evidence }: { id: string; status: string; evidence: string }) => api.post(`/memory/hypotheses/${id}/versions`, { status, evidence: evidence ? [{ type: "note", note: evidence }] : [] }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["hypotheses"] }),
  });
  const shown = submitted ? search.data?.items : recent.data?.items;
  const header = (
    <PageHeader system="System 09 · Market Memory" title="Everything you learned, searchable and versioned"
      lede="Finished experiments, simulations and investigations are indexed automatically with links to their evidence. Search combines BM25 (exact terms) with latent semantic analysis (related terms) — computed locally, no external model. Hypotheses keep an immutable version history." />
  );
  if (!auth.checked) return <div>{header}<Skeleton h={300} /></div>;
  if (!auth.signedIn) return <div>{header}<SignInPrompt what="your research memory and hypotheses" /></div>;
  return (
    <div>
      {header}
      <Grid cols={3}>
        <div className="space-y-4 lg:col-span-2">
          <Panel title="Search" subtitle="hybrid score = 0.6 · BM25 (normalised) + 0.4 · LSA cosine">
            <form onSubmit={(e) => { e.preventDefault(); setSubmitted(q.trim()); }} className="flex gap-2">
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. volatility clustering, funding carry, drawdown" className="flex-1" aria-label="Search memory" />
              <Button type="submit" variant="primary">Search</Button>
              {submitted ? <Button variant="ghost" onClick={() => { setSubmitted(""); setQ(""); }}>Clear</Button> : null}
            </form>
          </Panel>
          <Panel title={submitted ? `Results for “${submitted}”` : "Recent memory"}>
            {(submitted ? search : recent).isLoading ? <Skeleton h={200} /> : (submitted ? search : recent).isError ? <ErrorState error={(submitted ? search : recent).error} /> : !shown?.length ? (
              <EmptyState title={submitted ? "No matches" : "Memory is empty"} detail="Run an experiment, a simulation or an investigation — results are indexed automatically." />
            ) : (
              <ul className="space-y-2">
                {shown.map((m) => (
                  <li key={m.id} className="rounded-md border border-line bg-surface-2/50 p-3">
                    <div className="flex flex-wrap items-center gap-2"><Tag>{m.kind}</Tag><span className="text-sm font-medium text-ink">{m.title}</span>
                      {m.score !== undefined ? <span className="ml-auto font-mono text-[10px] text-ink-3">score {m.score.toFixed(3)} · bm25 {m.bm25?.toFixed(2)} · lsa {m.semantic?.toFixed(2)}</span> : <span className="ml-auto text-[10px] text-ink-3">{ago(m.updated_at)}</span>}
                    </div>
                    <p className="mt-1 line-clamp-3 text-xs whitespace-pre-line text-ink-2">{m.body}</p>
                    <div className="mt-1.5 flex flex-wrap gap-1">{m.tags.map((t) => <Tag key={t}>{t}</Tag>)}{m.links.slice(0, 3).map((l, i) => <span key={i} className="font-mono text-[10px] text-accent">{String(l.type)}:{String(l.id).slice(0, 14)}</span>)}</div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
        <div className="space-y-4">
          <Panel title="Add a note or discovery">
            <div className="space-y-2">
              <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title" className="w-full" aria-label="Note title" />
              <TextArea value={body} onChange={(e) => setBody(e.target.value)} placeholder="What did you observe? Link evidence ids where possible." className="w-full" />
              <Button onClick={() => note.mutate()} disabled={!title || note.isPending}>Save note</Button>
              {note.isError ? <ErrorState error={note.error} /> : null}
            </div>
          </Panel>
          <Panel title="Hypotheses" subtitle="proposed → testing → supported | rejected | inconclusive">
            <div className="mb-3 space-y-2">
              <Input value={hTitle} onChange={(e) => setHTitle(e.target.value)} placeholder="Short title" className="w-full" aria-label="Hypothesis title" />
              <TextArea value={hStmt} onChange={(e) => setHStmt(e.target.value)} placeholder="Falsifiable statement" className="min-h-16 w-full" />
              <Button onClick={() => createH.mutate()} disabled={hTitle.length < 3 || hStmt.length < 3}>Propose</Button>
            </div>
            {hyps.isLoading ? <Skeleton h={100} /> : (hyps.data?.items ?? []).map((h) => <HypCard key={h.id} h={h} onRevise={(status, evidence) => revise.mutate({ id: h.id, status, evidence })} />)}
            {revise.isError ? <ErrorState error={revise.error} /> : null}
          </Panel>
        </div>
      </Grid>
    </div>
  );
}

function HypCard({ h, onRevise }: { h: Hyp; onRevise: (status: string, evidence: string) => void }) {
  const [status, setStatus] = useState(NEXT[h.status]?.[0] ?? "testing");
  const [evidence, setEvidence] = useState("");
  const last = h.versions[h.versions.length - 1];
  return (
    <div className="mb-2 rounded-md border border-line bg-surface-2/50 p-2.5 text-xs">
      <div className="flex items-center gap-2"><StatusBadge status="hypothesis" compact /><span className="font-medium text-ink">{h.title}</span>
        <StatusPill tone={h.status === "supported" ? "good" : h.status === "rejected" ? "critical" : "neutral"}>{h.status} · v{h.current_version}</StatusPill></div>
      <p className="mt-1 text-ink-2">{last?.statement}</p>
      <div className="mt-2 flex flex-wrap items-end gap-2">
        <Field label="Next"><Select value={status} onChange={(e) => setStatus(e.target.value)} className="h-7 text-xs">{(NEXT[h.status] ?? []).map((s) => <option key={s} value={s}>{s}</option>)}</Select></Field>
        <Field label="Evidence"><Input value={evidence} onChange={(e) => setEvidence(e.target.value)} placeholder="exp_… / inv_…" className="h-7 w-32 text-xs" /></Field>
        <Button size="sm" onClick={() => onRevise(status, evidence)}>Add version</Button>
      </div>
      <Table dense head={["v", "Status", "Evidence"]} rows={h.versions.map((v) => [v.version, v.status, v.evidence.map((e) => String(e.note ?? e.id ?? "")).join(", ") || "—"])} />
    </div>
  );
}
