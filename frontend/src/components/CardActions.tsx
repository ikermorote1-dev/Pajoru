"use client";

import { type RefObject, useState } from "react";
import { Button } from "@/components/ui";
import { type Card, shareText } from "@/lib/card";
import { copyBlob, downloadBlob, svgToPng } from "@/lib/svgImage";

/** Download / copy the card as PNG, and share a published card's link. */
export function CardActions({ card, svg, link }: { card: Card; svg: RefObject<SVGSVGElement | null>; link?: string | null }) {
  const [note, setNote] = useState<string | null>(null);
  const png = async () => {
    if (!svg.current) throw new Error("the card is not on screen");
    return svgToPng(svg.current);
  };
  const run = (f: () => Promise<string>) => () => { f().then(setNote).catch((e: Error) => setNote(e.message)); };
  const text = shareText(card);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" onClick={run(async () => { downloadBlob(await png(), "pajoru-trader-card.png"); return "PNG downloaded."; })}>Download PNG</Button>
      <Button size="sm" onClick={run(async () => ((await copyBlob(await png())) ? "Image copied: paste it in X, Discord or Telegram." : "This browser cannot copy images; use Download PNG."))}>Copy image</Button>
      {link ? (
        <>
          <Button size="sm" onClick={run(async () => { await navigator.clipboard.writeText(link); return "Link copied."; })}>Copy link</Button>
          <a className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-ink-2 hover:text-ink" target="_blank" rel="noopener noreferrer"
            href={`https://x.com/intent/post?text=${encodeURIComponent(text)}&url=${encodeURIComponent(link)}`}>Share on X</a>
          <a className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-ink-2 hover:text-ink" target="_blank" rel="noopener noreferrer"
            href={`https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(text)}`}>Share on Telegram</a>
        </>
      ) : null}
      {note ? <span className="text-xs text-ink-3" role="status">{note}</span> : null}
    </div>
  );
}
