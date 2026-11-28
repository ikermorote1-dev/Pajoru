import type { PublishedCard } from "@/lib/card";

/** Server-side read of a published card (the browser uses the same-origin /api rewrite instead). */
export async function loadCard(id: string): Promise<PublishedCard | null> {
  if (!/^card_[0-9a-f]{16}$/.test(id)) return null;
  const base = process.env.NEXUS_API_URL ?? "http://127.0.0.1:8000";
  try {
    const r = await fetch(`${base}/api/v1/cards/${id}`, { cache: "no-store" });
    return r.ok ? ((await r.json()) as PublishedCard) : null;
  } catch {
    return null;
  }
}
