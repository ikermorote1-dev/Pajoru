"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { CardActions } from "@/components/CardActions";
import { TraderCard } from "@/components/TraderCard";
import { Button, EmptyState, ErrorState, Field, Input, Notice, PageHeader, Panel, SignInPrompt, Skeleton, Table } from "@/components/ui";
import { api } from "@/lib/api";
import type { Card } from "@/lib/card";
import { date } from "@/lib/format";
import { useAuth } from "@/lib/hooks";

interface Published { id: string; path: string; created_at: number; card: Card }

export default function TraderCardPage() {
  const auth = useAuth();
  const qc = useQueryClient();
  const [key, setKey] = useState("");
  const [oneR, setOneR] = useState("");
  const [showNumber, setShowNumber] = useState(false);
  const [published, setPublished] = useState<Published | null>(null);
  const svg = useRef<SVGSVGElement | null>(null);
  const valid = /^fp_(test|live)_\S+$/.test(key.trim());
  const body = () => ({ api_key: key.trim(), show_account_number: showNumber, ...(oneR ? { risk_amount: Number(oneR) } : {}) });
  const build = useMutation({ mutationFn: () => api.post<Card>("/risk/mfp/card", body()), onSuccess: () => setPublished(null) });
  const publish = useMutation({
    mutationFn: () => api.post<Published>("/risk/mfp/card/publish", body()),
    onSuccess: (p) => { setPublished(p); qc.invalidateQueries({ queryKey: ["my-cards"] }); },
  });
  const mine = useQuery({
    queryKey: ["my-cards"], enabled: auth.signedIn && auth.canResearch,
    queryFn: async () => (await api.get<{ items: Array<{ id: string; created_at: number; environment: string }> }>("/cards")).items,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete<{ deleted: boolean }>(`/cards/${id}`),
    onSuccess: (_, id) => { if (published?.id === id) setPublished(null); qc.invalidateQueries({ queryKey: ["my-cards"] }); },
  });
  const card = published?.card ?? build.data;
  const link = published && typeof window !== "undefined" ? `${window.location.origin}${published.path}` : null;

  return (
    <div>
      <PageHeader system="System 06c · Trader Card" title="Your trading, on one card"
        lede="Pajoru reads your MyFundedPerps account through the official API (read-only) and puts the facts on one card: your simulated chance of passing, whether your edge is real or still luck, how close you came to each loss limit, and where you stand on the Pass Map. Download it, or publish it at a link you can share and delete." />

      <Panel className="mb-4" title="Connect the account" subtitle="The key is used for this request only, never stored or logged. Pajoru sends only GET requests to MyFundedPerps.">
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (valid) build.mutate(); }}>
          <Field label="API key" hint="Settings → API Keys on MyFundedPerps; Read Only is enough">
            <Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder="fp_test_… or fp_live_…" className="w-80" />
          </Field>
          <Field label="1 R in USD (optional)" hint="for trades without a stop"><Input type="number" min={1} value={oneR} onChange={(e) => setOneR(e.target.value)} className="w-36" /></Field>
          <label className="flex items-center gap-2 pb-2 text-xs text-ink-2"><input type="checkbox" checked={showNumber} onChange={(e) => setShowNumber(e.target.checked)} /> Show my full account number</label>
          <Button type="submit" variant="primary" disabled={!valid || build.isPending}>{build.isPending ? "Reading the account…" : "Build my card"}</Button>
        </form>
        {build.isError ? <div className="mt-3"><ErrorState error={build.error} /></div> : null}
      </Panel>

      {build.isPending ? <Skeleton h={420} /> : !card ? (
        <EmptyState title="Connect an account to build your card" detail="Every figure comes from your own fills. The chance of passing is simulated from your own trades under your account's rules; the edge is called positive or negative only when its 95 % interval excludes zero." />
      ) : (
        <>
          {card.environment === "sandbox" ? <div className="mb-3"><Notice tone="warning">Sandbox account: the card says so on its face. Sandbox results are not funded-account results.</Notice></div> : null}
          <Panel className="mb-4">
            <div className="mx-auto max-w-5xl"><TraderCard card={card} svgRef={svg} /></div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
              <CardActions card={card} svg={svg} link={link} />
              {auth.checked && !auth.signedIn ? <SignInPrompt what="a shareable link for this card" compact /> : (
                <Button variant="primary" size="sm" onClick={() => publish.mutate()} disabled={!valid || publish.isPending || !!published}>
                  {published ? "Published" : publish.isPending ? "Publishing…" : "Publish a link"}
                </Button>
              )}
            </div>
            {publish.isError ? <div className="mt-3"><ErrorState error={publish.error} /></div> : null}
            {link ? <p className="mt-3 text-xs text-ink-2">Public link: <a className="font-mono text-accent hover:underline" href={published!.path}>{link}</a>. Anyone with it can see this card (no key, no fills, account number {card.account.number?.includes("••••") ? "masked" : "shown"}). Delete it below at any time.</p> : null}
            <p className="mt-2 text-[11px] text-ink-3">{card.fingerprint.note} {card.fingerprint.fills} fills · {card.fingerprint.sha256}</p>
          </Panel>
        </>
      )}

      {auth.signedIn && auth.canResearch ? (
        <Panel title="Your published cards" subtitle="Deleting a card makes its link stop working.">
          {mine.isLoading ? <Skeleton h={80} /> : (mine.data ?? []).length === 0 ? <p className="text-xs text-ink-3">None yet.</p> : (
            <Table dense head={["Link", "Account", "Published", ""]} rows={(mine.data ?? []).map((c) => [
              <a key="l" className="font-mono text-accent hover:underline" href={`/card/${c.id}`}>/card/{c.id}</a>, c.environment, date(c.created_at, true),
              <Button key="d" size="sm" variant="danger" onClick={() => remove.mutate(c.id)} disabled={remove.isPending}>Delete</Button>,
            ])} />
          )}
        </Panel>
      ) : null}
    </div>
  );
}
