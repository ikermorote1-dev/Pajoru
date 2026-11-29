"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Skeleton, StatusPill, Table } from "@/components/ui";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useMe } from "@/lib/hooks";

interface Key { id: string; name: string; prefix: string; scopes: string[]; created_at: number; last_used_at: number | null; revoked_at: number | null; key?: string }
interface OpenApi { paths: Record<string, Record<string, { summary?: string; tags?: string[] }>> }

const PY = `from nexus_sdk import NexusClient

nx = NexusClient("https://your-nexus-host", api_key="nxk_…")
btc = nx.find_series("BTCUSDT")
vol = nx.volatility(btc["id"], window=720)
print(vol.status, vol.value["annualised"]["yang_zhang"], vol.snapshots[0])

sim = nx.prop_challenge(profile_id="mfp-signature", account_size=50_000,
                        model={"win_rate": 0.45, "reward_risk": 1.8}, n_paths=5000)
print(sim.status, sim.value["best_risk_per_trade"])   # "simulated", 0.0075`;

const TS = `import { NexusClient } from "@nexus-omega/sdk";

const nx = new NexusClient({ baseUrl: "https://your-nexus-host", apiKey: "nxk_…" });
const regimes = await nx.regimes(seriesId, { states: 2, resolution: "4h" });
console.log(regimes.status, regimes.provenance.limitations);

const ws = nx.replaySocket(sessionId);           // point-in-time playback
ws.onmessage = (m) => console.log(JSON.parse(m.data).cursor);
ws.onopen = () => ws.send(JSON.stringify({ action: "play" }));`;

const CURL = `curl -H "Authorization: Bearer nxk_…" \\
  "https://your-nexus-host/api/v1/dna/1/garch?start=2024-01-01"`;

const AREA: Record<string, string> = {
  "risk-intelligence": "Account, rules and risk", "quant-laboratory": "Backtests", "control-center": "System status",
  "market-dna": "Volatility & regimes", "market-memory": "Notes", "research-network": "Shared research",
  "time-machine": "Replay", "butterfly-engine": "Scenarios", "event-intelligence": "Events", "ai-investigator": "Investigator",
  "market-twin": "Correlations", "trader-cards": "Trader cards", "bot-lab": "Bot tester", auth: "Sign-in and keys",
  data: "Market data", jobs: "Jobs", meta: "Health and methods",
};

export default function Developers() {
  const qc = useQueryClient();
  const me = useMe();
  const keys = useQuery({ queryKey: ["keys"], queryFn: async () => (await api.get<{ items: Key[] }>("/auth/keys")).items, enabled: me.data?.kind === "user", retry: false });
  const spec = useQuery({ queryKey: ["openapi"], queryFn: () => fetch("/api/v1/openapi.json").then((r) => r.json() as Promise<OpenApi>), staleTime: 3600_000 });
  const [name, setName] = useState("research notebook");
  const [scopes, setScopes] = useState<string[]>(["read"]);
  const create = useMutation({ mutationFn: () => api.post<Key>("/auth/keys", { name, scopes }), onSuccess: () => qc.invalidateQueries({ queryKey: ["keys"] }) });
  const revoke = useMutation({ mutationFn: (id: string) => api.delete(`/auth/keys/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["keys"] }) });
  const ops = Object.entries(spec.data?.paths ?? {}).flatMap(([path, methods]) => Object.entries(methods).map(([m, op]) => ({ method: m.toUpperCase(), path, summary: op.summary ?? "", tag: op.tags?.[0] ?? "" })));
  const byTag = ops.reduce<Record<string, number>>((a, o) => ({ ...a, [o.tag]: (a[o.tag] ?? 0) + 1 }), {});
  return (
    <div>
      <PageHeader title="API"
        lede="REST API with OpenAPI docs, WebSocket replay, API keys and Python and TypeScript clients."
        actions={<a href="/api/v1/docs" target="_blank" rel="noreferrer" className="rounded-md border border-line-strong px-3 py-2 text-sm text-ink hover:border-accent/60">Interactive docs ↗</a>} />
      <Grid cols={3} className="mb-4">
        <Panel title="API keys" subtitle="Keys are shown once, stored as SHA-256 hashes, and can never exceed your role" className="lg:col-span-2">
          {me.data?.kind !== "user" ? <EmptyState title="Sign in with a browser session to manage keys" action={<a className="text-xs text-accent" href="/login">Sign in →</a>} /> : (
            <>
              <div className="mb-3 flex flex-wrap items-end gap-3">
                <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
                <fieldset className="flex items-center gap-3 text-xs text-ink-2"><legend className="sr-only">Scopes</legend>
                  {["read", "research"].map((s) => <label key={s} className="flex items-center gap-1.5"><input type="checkbox" checked={scopes.includes(s)} onChange={(e) => setScopes(e.target.checked ? [...scopes, s] : scopes.filter((x) => x !== s))} />{s}</label>)}
                </fieldset>
                <Button variant="primary" onClick={() => create.mutate()} disabled={!name || !scopes.length || create.isPending}>Create key</Button>
              </div>
              {create.data?.key ? <Notice tone="warning">Copy this key now. It will not be shown again: <code className="font-mono break-all text-ink">{create.data.key}</code></Notice> : null}
              {create.isError ? <ErrorState error={create.error} /> : null}
              {keys.isLoading ? <Skeleton h={100} /> : (
                <Table dense head={["Name", "Prefix", "Scopes", "Created", "Last used", ""]} rows={(keys.data ?? []).map((k) => [
                  k.name, <span key="p" className="font-mono">{k.prefix}…</span>, k.scopes.join(", "), ago(k.created_at), k.last_used_at ? ago(k.last_used_at) : "never",
                  k.revoked_at ? <StatusPill key="r" tone="neutral">revoked</StatusPill> : <Button key="b" size="sm" variant="danger" onClick={() => revoke.mutate(k.id)}>Revoke</Button>,
                ])} empty="No keys yet" />
              )}
            </>
          )}
        </Panel>
        <Panel title="Endpoints by area">
          {spec.isLoading ? <Skeleton h={160} /> : <Table dense head={["Area", "Operations"]} rows={Object.entries(byTag).sort((a, b) => b[1] - a[1]).map(([t, n]) => [AREA[t] ?? t.replace(/-/g, " "), n])} />}
        </Panel>
      </Grid>
      <Grid cols={3}>
        <Panel title="Python SDK"><pre tabIndex={0} aria-label="Python SDK example" className="overflow-x-auto rounded-md bg-[#0e0f11] p-3 font-mono text-[11px] leading-relaxed text-ink-2">{PY}</pre></Panel>
        <Panel title="TypeScript SDK"><pre tabIndex={0} aria-label="TypeScript SDK example" className="overflow-x-auto rounded-md bg-[#0e0f11] p-3 font-mono text-[11px] leading-relaxed text-ink-2">{TS}</pre></Panel>
        <Panel title="cURL and limits">
          <pre tabIndex={0} aria-label="cURL example" className="overflow-x-auto rounded-md bg-[#0e0f11] p-3 font-mono text-[11px] text-ink-2">{CURL}</pre>
          <ul className="mt-3 list-disc space-y-1 pl-4 text-xs text-ink-2">
            <li>Errors: <code className="font-mono">{"{error: {code, message, details, request_id}}"}</code></li>
            <li>429 responses carry <code className="font-mono">Retry-After</code>; heavy POSTs cost 10 tokens.</li>
            <li>Long work returns <code className="font-mono">202</code> + a job to poll.</li>
            <li>Breaking changes are blocked by an OpenAPI contract test in CI.</li>
          </ul>
        </Panel>
      </Grid>
      {spec.isError ? <ErrorState error={spec.error} /> : null}
    </div>
  );
}
