"use client";

import { type ButtonHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type InputHTMLAttributes, useId, useState } from "react";
import type { EpistemicStatus, Result } from "@/lib/api";
import { ApiError } from "@/lib/api";
import { date, shortHash } from "@/lib/format";

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/* ------------------------------------------------------------------ layout */
export function PageHeader({ system, title, lede, actions }: { system: string; title: string; lede: string; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
      <div className="max-w-3xl">
        <p className="mb-1 font-mono text-[11px] tracking-[0.18em] text-accent uppercase">{system}</p>
        <h1 className="text-2xl font-semibold tracking-tight text-ink md:text-[28px]">{title}</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-2">{lede}</p>
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

export function Panel({ title, subtitle, actions, children, className, dense }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  dense?: boolean;
}) {
  return (
    <section className={cx("rounded-[var(--radius-panel)] border border-line bg-surface/90 shadow-[var(--shadow-panel)] backdrop-blur", className)}>
      {title || actions ? (
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            {title ? <h2 className="text-[13px] font-semibold tracking-wide text-ink">{title}</h2> : null}
            {subtitle ? <p className="mt-0.5 text-xs text-ink-3">{subtitle}</p> : null}
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
        </div>
      ) : null}
      <div className={dense ? "p-2" : "p-4"}>{children}</div>
    </section>
  );
}

export function Grid({ children, cols = 3, className }: { children: ReactNode; cols?: 2 | 3 | 4; className?: string }) {
  const c = { 2: "lg:grid-cols-2", 3: "lg:grid-cols-3", 4: "md:grid-cols-2 xl:grid-cols-4" }[cols];
  return <div className={cx("grid grid-cols-1 gap-4", c, className)}>{children}</div>;
}

/* ------------------------------------------------------------------ stat tiles */
export function Stat({ label, value, hint, status, tone }: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  status?: EpistemicStatus;
  tone?: "good" | "warning" | "critical";
}) {
  const toneCls = tone === "good" ? "text-good" : tone === "warning" ? "text-warning" : tone === "critical" ? "text-critical" : "text-ink";
  return (
    <div className="rounded-lg border border-line bg-surface-2/60 px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[11px] font-medium tracking-wide text-ink-3 uppercase">{label}</p>
        {status ? <StatusBadge status={status} compact /> : null}
      </div>
      <p className={cx("mt-1.5 text-2xl font-semibold tracking-tight", toneCls)}>{value}</p>
      {hint ? <p className="mt-0.5 text-xs text-ink-3">{hint}</p> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ epistemic badges */
const STATUS_STYLE: Record<EpistemicStatus, { cls: string; label: string; glyph: string; meaning: string }> = {
  observed: { cls: "border-st-observed/40 bg-st-observed/10 text-st-observed", label: "Observed", glyph: "◉", meaning: "Raw provider data after validation" },
  calculated: { cls: "border-st-calculated/40 bg-st-calculated/10 text-st-calculated", label: "Calculated", glyph: "∑", meaning: "Deterministic function of observed data" },
  estimated: { cls: "border-st-estimated/40 bg-st-estimated/10 text-st-estimated", label: "Estimated", glyph: "≈", meaning: "Statistical estimate with uncertainty" },
  hypothesis: { cls: "border-st-hypothesis/40 bg-st-hypothesis/10 text-st-hypothesis", label: "Hypothesis", glyph: "?", meaning: "A claim proposed for testing" },
  simulated: { cls: "border-st-simulated/40 bg-st-simulated/10 text-st-simulated", label: "Simulated", glyph: "⟳", meaning: "Model output under assumptions — not a forecast" },
  unknown: { cls: "border-st-unknown/40 bg-st-unknown/10 text-st-unknown", label: "Unknown", glyph: "∅", meaning: "Information the system does not have" },
};

export function StatusBadge({ status, compact }: { status: EpistemicStatus; compact?: boolean }) {
  const s = STATUS_STYLE[status] ?? STATUS_STYLE.unknown;
  return (
    <span title={s.meaning} className={cx("inline-flex items-center gap-1 rounded-full border font-mono uppercase", s.cls, compact ? "px-1.5 py-0 text-[9px] tracking-wider" : "px-2 py-0.5 text-[10px] tracking-wider")}>
      <span aria-hidden>{s.glyph}</span>
      {s.label}
    </span>
  );
}

export function SyntheticBadge() {
  return (
    <span title="Generated by a documented model — not market data" className="inline-flex items-center gap-1 rounded-full border border-warning/50 bg-warning/10 px-2 py-0.5 font-mono text-[10px] tracking-wider text-warning uppercase">
      <span aria-hidden>⚠</span> Synthetic
    </span>
  );
}

/* ------------------------------------------------------------------ provenance */
export function Provenance({ result }: { result: Result<unknown> }) {
  const [open, setOpen] = useState(false);
  const p = result.provenance;
  return (
    <div className="mt-3 border-t border-line pt-3 text-xs text-ink-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <StatusBadge status={result.status} />
        <span className="font-mono">{p.method_id}</span>
        {p.data_snapshots.slice(0, 2).map((h) => (
          <span key={h} className="font-mono" title={h}>data {shortHash(h, 8)}</span>
        ))}
        {p.seed !== null ? <span className="font-mono">seed {p.seed}</span> : null}
        <span>computed {date(p.computed_at, true)}</span>
        <button type="button" onClick={() => setOpen(!open)} className="ml-auto text-accent hover:text-accent-strong" aria-expanded={open}>
          {open ? "Hide methodology" : "Methodology & limitations"}
        </button>
      </div>
      {open ? (
        <div className="mt-3 grid gap-3 md:grid-cols-2">
          <div>
            <p className="mb-1 font-semibold text-ink-2">{p.method}</p>
            {p.assumptions.length ? <List title="Assumptions" items={p.assumptions} /> : null}
            {p.references.length ? <p className="mt-2">References: {p.references.join("; ")}</p> : null}
          </div>
          <div>{p.limitations.length ? <List title="Limitations" items={p.limitations} /> : null}</div>
        </div>
      ) : null}
      {result.warnings.length ? (
        <ul className="mt-2 space-y-1">
          {result.warnings.map((w) => (
            <li key={w} className="flex gap-2 text-warning"><span aria-hidden>⚠</span><span>{w}</span></li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function List({ title, items }: { title: string; items: string[] }) {
  return (
    <div>
      <p className="mb-1 text-[11px] tracking-wide uppercase">{title}</p>
      <ul className="list-disc space-y-1 pl-4 text-ink-2">{items.map((i) => <li key={i}>{i}</li>)}</ul>
    </div>
  );
}

/* ------------------------------------------------------------------ controls */
export function Button({ variant = "secondary", size = "md", className, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; size?: "sm" | "md" }) {
  const v = {
    primary: "bg-accent text-[#04111d] hover:bg-accent-strong font-semibold",
    secondary: "border border-line-strong bg-surface-2 text-ink hover:border-accent/60 hover:text-accent-strong",
    ghost: "text-ink-2 hover:bg-surface-3 hover:text-ink",
    danger: "border border-critical/50 text-critical hover:bg-critical/10",
  }[variant];
  const s = size === "sm" ? "h-7 px-2.5 text-xs" : "h-9 px-3.5 text-sm";
  return <button type="button" className={cx("inline-flex items-center justify-center gap-1.5 rounded-md transition disabled:cursor-not-allowed disabled:opacity-50", v, s, className)} {...rest} />;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-ink-3">
      <span className="font-medium tracking-wide uppercase">{label}</span>
      {children}
      {hint ? <span className="text-[11px] text-ink-3">{hint}</span> : null}
    </label>
  );
}

const control = "h-9 rounded-md border border-line-strong bg-surface-2 px-2.5 text-sm text-ink outline-none transition hover:border-accent/40 focus:border-accent";

export function Select({ className, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cx(control, "pr-7", className)} {...rest} />;
}

export function Input({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cx(control, className)} {...rest} />;
}

export function TextArea({ className, ...rest }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cx("min-h-24 rounded-md border border-line-strong bg-surface-2 px-3 py-2 text-sm text-ink outline-none focus:border-accent", className)} {...rest} />;
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: Array<{ id: T; label: string }>; value: T; onChange: (v: T) => void }) {
  const id = useId();
  return (
    <div role="tablist" aria-label="Views" className="inline-flex rounded-md border border-line bg-surface-2 p-0.5">
      {tabs.map((t) => (
        <button key={t.id} id={`${id}-${t.id}`} role="tab" type="button" aria-selected={value === t.id} onClick={() => onChange(t.id)}
          className={cx("rounded px-3 py-1.5 text-xs font-medium transition", value === t.id ? "bg-surface-3 text-accent-strong" : "text-ink-3 hover:text-ink")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ tables */
export function Table({ head, rows, empty = "No rows", dense }: { head: ReactNode[]; rows: ReactNode[][]; empty?: string; dense?: boolean }) {
  if (!rows.length) return <EmptyState title={empty} />;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-line text-[11px] tracking-wide text-ink-3 uppercase">
            {head.map((h, i) => <th key={i} className={cx("font-medium", dense ? "px-2 py-1.5" : "px-3 py-2")}>{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line/60 last:border-0 hover:bg-surface-3/40">
              {r.map((c, j) => <td key={j} className={cx("align-top text-ink-2", dense ? "px-2 py-1.5" : "px-3 py-2")}>{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ states */
export function Skeleton({ h = 160, className }: { h?: number; className?: string }) {
  return <div aria-busy="true" aria-label="Loading" className={cx("skeleton w-full rounded-md", className)} style={{ height: h }} />;
}

export function EmptyState({ title, detail, action }: { title: string; detail?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-md border border-dashed border-line-strong px-4 py-10 text-center">
      <p className="text-sm font-medium text-ink-2">{title}</p>
      {detail ? <p className="max-w-md text-xs text-ink-3">{detail}</p> : null}
      {action}
    </div>
  );
}

/** Neutral prompt for content that belongs to a signed-in researcher (not an error). */
export function SignInPrompt({ what, compact = false }: { what: string; compact?: boolean }) {
  const link = <a href="/login" className="text-xs text-accent hover:underline">Sign in →</a>;
  if (compact) return <p className="text-xs leading-relaxed text-ink-3">Sign in to see {what}. {link}</p>;
  return <EmptyState title={`Sign in to see ${what}`} detail="Analytics are public on this deployment; private research items belong to a researcher account." action={link} />;
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error instanceof ApiError ? error : null;
  const auth = e?.status === 401;
  return (
    <div role="alert" className="rounded-md border border-critical/40 bg-critical/5 px-4 py-3 text-sm">
      <p className="flex items-center gap-2 font-medium text-critical"><span aria-hidden>✕</span>{auth ? "Sign in required" : e?.code === "insufficient_data" ? "Not enough data" : "Request failed"}</p>
      <p className="mt-1 text-ink-2">{e ? e.message : String(error)}</p>
      {e?.requestId ? <p className="mt-1 font-mono text-[11px] text-ink-3">request {e.requestId}</p> : null}
      <div className="mt-2 flex gap-2">
        {auth ? <a href="/login" className="text-xs text-accent hover:underline">Sign in →</a> : null}
        {onRetry ? <Button size="sm" onClick={onRetry}>Retry</Button> : null}
      </div>
    </div>
  );
}

export function Notice({ tone = "info", children }: { tone?: "info" | "warning" | "simulated"; children: ReactNode }) {
  const cls = tone === "warning" ? "border-warning/40 bg-warning/5 text-warning" : tone === "simulated" ? "border-st-simulated/40 bg-st-simulated/5 text-st-simulated" : "border-accent/30 bg-accent/5 text-accent-strong";
  const glyph = tone === "warning" ? "⚠" : tone === "simulated" ? "⟳" : "ℹ";
  return <div className={cx("flex gap-2 rounded-md border px-3 py-2 text-xs leading-relaxed", cls)}><span aria-hidden>{glyph}</span><div>{children}</div></div>;
}

export function Progress({ value, label }: { value: number; label?: string }) {
  return (
    <div className="w-full">
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-3" role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded-full bg-accent transition-all" style={{ width: `${Math.max(2, value * 100)}%` }} />
      </div>
      {label ? <p className="mt-1 text-[11px] text-ink-3">{label}</p> : null}
    </div>
  );
}

export function Tag({ children }: { children: ReactNode }) {
  return <span className="inline-flex items-center rounded border border-line-strong px-1.5 py-0.5 font-mono text-[10px] text-ink-2">{children}</span>;
}

export function StatusPill({ tone, children }: { tone: "good" | "warning" | "serious" | "critical" | "neutral"; children: ReactNode }) {
  const map = {
    good: ["text-good border-good/40 bg-good/10", "✓"],
    warning: ["text-warning border-warning/40 bg-warning/10", "!"],
    serious: ["text-serious border-serious/40 bg-serious/10", "!"],
    critical: ["text-critical border-critical/40 bg-critical/10", "✕"],
    neutral: ["text-ink-2 border-line-strong bg-surface-3", "•"],
  } as const;
  const [cls, glyph] = map[tone];
  return <span className={cx("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium", cls)}><span aria-hidden>{glyph}</span>{children}</span>;
}
