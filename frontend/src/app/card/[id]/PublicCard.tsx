"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRef } from "react";
import { CardActions } from "@/components/CardActions";
import { TraderCard } from "@/components/TraderCard";
import { EmptyState, Notice, PageHeader, Panel, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import type { PublishedCard } from "@/lib/card";
import { date } from "@/lib/format";

export function PublicCard({ id, initial }: { id: string; initial: PublishedCard | null }) {
  const svg = useRef<SVGSVGElement | null>(null);
  const q = useQuery({
    queryKey: ["card", id],
    queryFn: () => api.get<PublishedCard>(`/cards/${encodeURIComponent(id)}`),
    initialData: initial ?? undefined,
    retry: false,
  });
  const p = q.data;
  return (
    <div>
      <PageHeader system="Trader Card" title="A trader's record, read from the MyFundedPerps API"
        lede="This card was computed by Pajoru from the account's own fills, through the official MyFundedPerps API (read-only), and published by its owner. The chance of passing is a simulation from those trades under the account's rules, not a prediction." />
      {q.isLoading ? <Skeleton h={420} /> : !p ? (
        <EmptyState title="This card does not exist or was deleted" detail="Its owner may have unpublished it." action={<Link href="/card" className="text-xs text-accent hover:underline">Make your own card →</Link>} />
      ) : (
        <>
          {p.card.environment === "sandbox" ? <div className="mb-3"><Notice tone="warning">Sandbox account: simulated balance, not a funded account.</Notice></div> : null}
          <Panel className="mb-4">
            <div className="mx-auto max-w-5xl"><TraderCard card={p.card} svgRef={svg} /></div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
              <CardActions card={p.card} svg={svg} link={typeof window !== "undefined" ? window.location.href : null} />
              <Link href="/card" className="text-xs text-accent hover:underline">Make your own card →</Link>
            </div>
          </Panel>
          <Panel title="How to read it">
            <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-ink-2">
              <li>Published {date(p.created_at, true)}. Data read on {date(p.card.computed_at, true)} by Pajoru {p.card.engine_version}.</li>
              <li>The edge is called positive or negative only when the 95 % interval of the result per trade excludes zero.</li>
              <li>The Pass Map colours each win rate and payoff by the simulated chance of passing these rules. The pink point is this account; the cloud is the same trades resampled, a picture of how much luck is in the point.</li>
              <li>Fingerprint: SHA-256 {p.card.fingerprint.sha256} of the {p.card.fingerprint.fills} fills read. The same fills give the same hash; it shows which data the card came from, not who computed it.</li>
            </ul>
          </Panel>
        </>
      )}
    </div>
  );
}
