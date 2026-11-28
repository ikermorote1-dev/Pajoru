"use client";

import type { Series } from "@/lib/api";
import { Select, SyntheticBadge } from "@/components/ui";

export function seriesLabel(s: Series): string {
  return `${s.symbol} · ${s.resolution} · ${s.provider}`;
}

export function SeriesPicker({ items, value, onChange, label = "Series" }: { items: Series[]; value: number | undefined; onChange: (id: number) => void; label?: string }) {
  const current = items.find((s) => s.id === value);
  return (
    <div className="flex items-center gap-2">
      <Select aria-label={label} value={value ?? ""} onChange={(e) => onChange(Number(e.target.value))} className="min-w-56">
        {items.map((s) => <option key={s.id} value={s.id}>{seriesLabel(s)}{s.synthetic && !seriesLabel(s).includes("synthetic") ? " (synthetic)" : ""}</option>)}
      </Select>
      {current?.synthetic ? <SyntheticBadge /> : null}
    </div>
  );
}

export function MultiSeriesPicker({ items, value, onChange, max = 12 }: { items: Series[]; value: number[]; onChange: (ids: number[]) => void; max?: number }) {
  const toggle = (id: number) => {
    if (value.includes(id)) onChange(value.filter((v) => v !== id));
    else if (value.length < max) onChange([...value, id]);
  };
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label="Series selection">
      {items.map((s) => {
        const on = value.includes(s.id);
        return (
          <button key={s.id} type="button" onClick={() => toggle(s.id)} aria-pressed={on}
            className={`rounded-md border px-2 py-1 font-mono text-[11px] transition ${on ? "border-accent/60 bg-accent/10 text-accent-strong" : "border-line-strong text-ink-3 hover:text-ink"}`}>
            {s.symbol}
          </button>
        );
      })}
    </div>
  );
}

/** Real and synthetic series must never be mixed in one analysis: offer one family at a time. */
export function familyOf(items: Series[], synthetic: boolean): Series[] {
  return items.filter((s) => s.synthetic === synthetic);
}
