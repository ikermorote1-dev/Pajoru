"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button, EmptyState, ErrorState, Grid, PageHeader, Panel, Progress, SignInPrompt, Skeleton, Stat, StatusBadge, StatusPill, Table, TextArea } from "@/components/ui";
import { api, type EpistemicStatus, type Job, waitForJob } from "@/lib/api";
import { ago, num, pct } from "@/lib/format";
import { useAuth } from "@/lib/hooks";

interface Claim { text: string; evidence_ids: string[]; kind: string; verified: boolean; issues: string[]; numbers_checked: number }
interface Evidence { id: string; agent: string; tool: string; status: EpistemicStatus; summary: string; values: Record<string, unknown>; data_snapshots: string[]; limitations: string[] }
interface InvResult {
  question: string;
  plan: { intent: string[]; assets: string[]; agents: string[]; notes: string[] };
  evidence: Evidence[];
  tool_calls: Array<{ agent: string; tool: string; ok: boolean; evidence?: string; error?: { message: string } }>;
  report: { title: string; summary: string; claims: Claim[]; open_questions: string[]; grounding: { claims: number; verified: number; rejected: number; score: number; numbers_checked: number } };
  trace: Array<{ agent: string; action: string; provider?: string; model?: string }>;
  llm: { planner: string; writer: string; writer_model: string; cost_usd: number; tokens: number };
}
interface Investigation { id: string; question: string; status: string; grounding_score: number | null; created_at: number; result?: InvResult; title?: string }

const KIND_STATUS: Record<string, EpistemicStatus> = { observation: "observed", calculation: "calculated", estimate: "estimated", hypothesis: "hypothesis", unknown: "unknown" };
const EXAMPLES = [
  "Why was BTC volatile and how did it move with ETH?",
  "What happened during the largest shocks in SOL and were they linked to documented events?",
  "How risky has BNB been over the last year?",
];

export default function Investigator() {
  const qc = useQueryClient();
  const [question, setQuestion] = useState(EXAMPLES[0]);
  const [job, setJob] = useState<Job | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const auth = useAuth();
  const list = useQuery({ queryKey: ["investigations"], queryFn: async () => (await api.get<{ items: Investigation[] }>("/investigations")).items, enabled: auth.signedIn });
  const agents = useQuery({ queryKey: ["agents"], queryFn: async () => (await api.get<{ items: Array<{ agent: string; role: string; tools: string[] }> }>("/investigations/agents")).items });
  const run = useMutation({
    mutationFn: async () => {
      const ref = await api.post<{ id: string; poll: string }>("/investigations", { question });
      await waitForJob(ref.poll.split("/").pop() as string, setJob);
      return ref.id;
    },
    onSuccess: (id) => { setSelected(id); setJob(null); qc.invalidateQueries({ queryKey: ["investigations"] }); },
  });
  const activeId = selected ?? list.data?.[0]?.id ?? null;
  const detail = useQuery({ queryKey: ["investigation", activeId], queryFn: () => api.get<Investigation>(`/investigations/${activeId}`), enabled: !!activeId && auth.signedIn });
  const agentTable = (
    <Panel title="Agents and permissions" subtitle="Each agent may call only the tools listed; violations raise and are logged">
      {agents.isError ? <ErrorState error={agents.error} /> : (
        <Table dense head={["Agent", "Tools"]} rows={(agents.data ?? []).map((a) => [<span key="a" className="text-ink" title={a.role}>{a.agent.replace(/_/g, " ")}</span>, <span key="t" className="font-mono text-[10px]">{a.tools.join(", ") || "none (ledger only)"}</span>])} />
      )}
    </Panel>
  );
  const r = detail.data?.result;
  return (
    <div>
      <PageHeader system="System 05 · AI Market Investigator" title="Ask a question. Get evidence, not stories."
        lede="Eight agents with enforced tool permissions build an evidence ledger from deterministic analytics. The report generator may only cite that ledger; a verifier checks every number, date, asset and causal phrase and rejects forward-looking language. Causes stay unknown unless a documented event matches." />
      <Grid cols={3} className="mb-4">
        <Panel title="New investigation" className="lg:col-span-2">
          <TextArea value={question} onChange={(e) => setQuestion(e.target.value)} className="w-full" aria-label="Question" />
          <div className="mt-2 flex flex-wrap gap-2">
            {EXAMPLES.map((q) => <button key={q} type="button" onClick={() => setQuestion(q)} className="rounded border border-line-strong px-2 py-1 text-[11px] text-ink-3 hover:text-ink">{q}</button>)}
          </div>
          <div className="mt-3 flex items-center gap-3">
            <Button variant="primary" onClick={() => run.mutate()} disabled={run.isPending || question.length < 5 || (auth.checked && !auth.canResearch)}>{run.isPending ? "Investigating…" : "Investigate"}</Button>
            {auth.checked && !auth.canResearch ? <span className="text-xs text-ink-3">Running an investigation needs a researcher account. <a href="/login" className="text-accent hover:underline">Sign in →</a></span> : null}
            {job ? <div className="flex-1"><Progress value={job.progress} label={`${job.status}${job.message ? ` — ${job.message}` : ""}`} /></div> : null}
          </div>
          {run.isError ? <div className="mt-3"><ErrorState error={run.error} /></div> : null}
        </Panel>
        <Panel title="Past investigations">
          {auth.checked && !auth.signedIn ? <SignInPrompt what="your investigations" compact /> : list.isLoading ? <Skeleton h={140} /> : list.isError ? <ErrorState error={list.error} /> : (list.data ?? []).length === 0 ? <p className="text-xs text-ink-3">None yet.</p> : (
            <ul className="max-h-56 space-y-1.5 overflow-y-auto">
              {(list.data ?? []).map((i) => (
                <li key={i.id}>
                  <button type="button" onClick={() => setSelected(i.id)} className={`w-full rounded-md border px-2.5 py-1.5 text-left text-xs ${i.id === activeId ? "border-accent/50 bg-accent/5 text-ink" : "border-line text-ink-2 hover:text-ink"}`}>
                    <span className="line-clamp-1">{i.question}</span>
                    <span className="mt-0.5 flex justify-between font-mono text-[10px] text-ink-3"><span>{i.status}</span><span>{i.grounding_score !== null ? `grounding ${pct(i.grounding_score, 0)}` : ""} · {ago(i.created_at)}</span></span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </Grid>

      {detail.isLoading ? <Skeleton h={300} /> : detail.isError ? <ErrorState error={detail.error} /> : !r ? (
        <Grid cols={3}>
          <div className="lg:col-span-2"><EmptyState title="Run an investigation to see the evidence ledger and the verified report" detail="The offline provider works without any API key: plans and narratives are built deterministically from the evidence ledger, then verified claim by claim." /></div>
          {agentTable}
        </Grid>
      ) : (
        <>
          <Grid cols={4} className="mb-4">
            <Stat label="Grounding score" value={pct(r.report.grounding.score, 0)} tone={r.report.grounding.score === 1 ? "good" : "warning"} hint={`${r.report.grounding.verified}/${r.report.grounding.claims} claims verified`} />
            <Stat label="Numbers checked" value={r.report.grounding.numbers_checked} hint="against cited evidence" />
            <Stat label="Evidence items" value={r.evidence.length} hint={`${r.tool_calls.length} tool calls`} />
            <Stat label="Writer" value={r.llm.writer} hint={`${r.llm.writer_model} · ${num(r.llm.tokens, 0)} tokens · $${r.llm.cost_usd.toFixed(4)}`} />
          </Grid>
          <Grid cols={3}>
            <Panel title={r.report.title} subtitle={r.report.summary} className="lg:col-span-2">
              <ol className="space-y-3">
                {r.report.claims.map((c, i) => (
                  <li key={i} className={`rounded-md border px-3 py-2.5 ${c.verified ? "border-line bg-surface-2/50" : "border-critical/40 bg-critical/5"}`}>
                    <div className="mb-1 flex flex-wrap items-center gap-2">
                      <StatusBadge status={KIND_STATUS[c.kind] ?? "unknown"} compact />
                      {c.verified ? <StatusPill tone="good">verified</StatusPill> : <StatusPill tone="critical">rejected</StatusPill>}
                      {c.evidence_ids.map((e) => <a key={e} href={`#${e}`} className="font-mono text-[10px] text-accent hover:underline">[{e}]</a>)}
                    </div>
                    <p className="text-sm leading-relaxed text-ink">{c.text}</p>
                    {c.issues.length ? <ul className="mt-1 text-xs text-critical">{c.issues.map((x) => <li key={x}>✕ {x}</li>)}</ul> : null}
                  </li>
                ))}
              </ol>
              {r.report.open_questions.length ? <div className="mt-4"><p className="mb-1 text-[11px] tracking-wide text-ink-3 uppercase">Open questions</p><ul className="list-disc pl-5 text-sm text-ink-2">{r.report.open_questions.map((q) => <li key={q}>{q}</li>)}</ul></div> : null}
            </Panel>
            <div className="space-y-4">
              <Panel title="Plan and trace" subtitle={`intent: ${r.plan.intent.join(", ")} · assets: ${r.plan.assets.join(", ")}`}>
                <ol className="space-y-1.5 text-xs">
                  {r.tool_calls.map((t, i) => (
                    <li key={i} className="flex items-center justify-between gap-2">
                      <span className="text-ink-2"><span className="font-mono text-ink-3">{t.agent.replace(/_/g, " ")}</span> → <span className="font-mono text-ink">{t.tool}</span></span>
                      {t.ok ? <span className="font-mono text-[10px] text-accent">{t.evidence}</span> : <span className="text-[10px] text-warning" title={t.error?.message}>skipped</span>}
                    </li>
                  ))}
                </ol>
                {r.plan.notes.map((n) => <p key={n} className="mt-2 text-[11px] text-warning">⚠ {n}</p>)}
              </Panel>
              {agentTable}
            </div>
          </Grid>
          <Panel title="Evidence ledger" subtitle="Every citable fact, with its tool, epistemic status and input-data hash" className="mt-4">
            <div className="grid gap-2 md:grid-cols-2">
              {r.evidence.map((e) => (
                <div key={e.id} id={e.id} className="rounded-md border border-line bg-surface-2/40 p-2.5 text-xs">
                  <div className="mb-1 flex items-center gap-2"><span className="font-mono text-accent">{e.id}</span><StatusBadge status={e.status} compact /><span className="font-mono text-ink-3">{e.tool}</span></div>
                  <p className="text-ink-2">{e.summary}</p>
                  {e.data_snapshots[0] ? <p className="mt-1 font-mono text-[10px] text-ink-3">data {e.data_snapshots[0].slice(0, 16)}…</p> : null}
                </div>
              ))}
            </div>
          </Panel>
        </>
      )}
    </div>
  );
}
