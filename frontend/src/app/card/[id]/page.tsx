import type { Metadata } from "next";
import { headers } from "next/headers";
import { pctText } from "@/lib/card";
import { loadCard } from "./load";
import { PublicCard } from "./PublicCard";

type Params = { params: Promise<{ id: string }> };

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { id } = await params;
  const p = await loadCard(id);
  if (!p) return { title: "Trader Card" };
  const c = p.card;
  const title = c.odds ? `${pctText(c.odds.p_pass)} chance of passing · Trader Card` : "Trader Card";
  // absolute preview-image URLs for link unfurls, from the request (Caddy forwards host and scheme)
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host");
  const proto = h.get("x-forwarded-proto") ?? "http";
  const metadataBase = host && /^[\w.:-]+$/.test(host) ? new URL(`${proto === "https" ? "https" : "http"}://${host}`) : undefined;
  const description = `${c.trades.count} trades read from the MyFundedPerps API${c.environment === "sandbox" ? " (sandbox account)" : ""}. ${c.edge.text}`;
  return { metadataBase, title, description, openGraph: { title, description, type: "article" }, twitter: { card: "summary_large_image", title, description } };
}

export default async function Page({ params }: Params) {
  const { id } = await params;
  return <PublicCard id={id} initial={await loadCard(id)} />;
}
