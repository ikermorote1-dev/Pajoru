"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, useState, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useMe, useSeries } from "@/lib/hooks";
import { cx } from "@/components/ui";
import { useMfp } from "@/lib/mfp";
import { NAV } from "./nav";

function Logo() {
  return (
    <Link href="/" className="group block px-2 leading-none" aria-label="Pajoru home">
      <span className="text-[19px] font-semibold tracking-[-0.035em] text-ink">Pajoru</span>
      <span className="label mt-1.5 block !text-[9.5px] !tracking-[0.16em] group-hover:!text-ink-2">Evaluation risk desk</span>
    </Link>
  );
}

/* minutes to the next midnight in New York, re-read every 20 s; null on the server */
function nyMinutes(): number {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "numeric", hourCycle: "h23" }).formatToParts(new Date());
  const h = Number(parts.find((p) => p.type === "hour")?.value ?? 0);
  const m = Number(parts.find((p) => p.type === "minute")?.value ?? 0);
  return 24 * 60 - (h * 60 + m);
}
const subscribeClock = (cb: () => void) => { const t = setInterval(cb, 20_000); return () => clearInterval(t); };

function ResetClock() {
  const mins = useSyncExternalStore(subscribeClock, nyMinutes, () => null);
  if (mins === null) return null;
  return (
    <span className="hidden items-center gap-2 border-l border-line pl-3 text-xs md:inline-flex" title="Daily loss limits reset at midnight New York">
      <span className="label">NY reset</span>
      <span className="num text-ink">{Math.floor(mins / 60)}h {String(mins % 60).padStart(2, "0")}m</span>
    </span>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-6 overflow-y-auto px-3 py-6">
      <Logo />
      {NAV.map((g) => {
        const list = (
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = path === it.href || path.startsWith(`${it.href}/`);
              return (
                <li key={it.href}>
                  <Link href={it.href} onClick={onNavigate} aria-current={active ? "page" : undefined}
                    title={it.blurb}
                    className={cx("relative flex items-center rounded-[3px] px-2.5 py-[7px] text-[13px] transition",
                      active ? "bg-gradient-to-r from-accent/[0.13] to-transparent font-medium text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink")}>
                    {active ? <span aria-hidden className="absolute inset-y-1.5 left-0 w-[2px] rounded-full bg-accent shadow-[0_0_8px_rgb(242_181_68/0.6)]" /> : null}
                    {it.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        );
        if (g.collapsed) {
          const inside = g.items.some((it) => path === it.href || path.startsWith(`${it.href}/`));
          return (
            <details key={g.group} open={inside} className="group">
              <summary className="mb-1 cursor-pointer list-none px-2 text-xs font-medium text-ink-3 hover:text-ink-2">
                <span className="inline-block w-3 transition group-open:rotate-90">›</span>{g.group} <span className="text-ink-3/70">· market research</span>
              </summary>
              {list}
            </details>
          );
        }
        return (
          <div key={g.group}>
            <p className="label mb-2 px-2.5">{g.group}</p>
            {list}
          </div>
        );
      })}
      <p className="mt-auto px-2 text-[10px] leading-relaxed text-ink-3">
        Simulations are not forecasts. Not investment advice.
      </p>
      <p className="mt-2 px-2 text-[10px] leading-relaxed text-ink-3">
        Price charts: <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" className="underline decoration-line-strong hover:text-ink-2">TradingView Lightweight Charts™</a>, Copyright © TradingView, Inc.
      </p>
    </nav>
  );
}

function MfpStatus() {
  const { held, connectDemo, disconnect } = useMfp();
  const [busy, setBusy] = useState(false);
  const recorded = held?.demoRecordedAt ? new Date(held.demoRecordedAt).toISOString().slice(0, 16).replace("T", " ") : null;
  return (
    <div className="flex min-w-0 items-center gap-2 border-l border-line pl-3 text-xs">
      {held ? (
        <>
          <span className={cx("pulse h-1.5 w-1.5 shrink-0 rounded-full", recorded ? "bg-warning text-warning" : "bg-good text-good")} aria-hidden />
          <span className="truncate text-ink-2">
            {recorded ? <>Demo · recorded sandbox account, {recorded} UTC</> : <>MyFundedPerps {held.environment} account connected</>}
          </span>
          <button type="button" onClick={disconnect} className="shrink-0 rounded px-1.5 py-0.5 text-ink-3 hover:bg-surface-3 hover:text-ink">{recorded ? "Exit demo" : "Disconnect"}</button>
        </>
      ) : (
        <>
          <span className="hidden text-ink-3 sm:inline">No account connected</span>
          <button type="button" disabled={busy} onClick={async () => { setBusy(true); try { await connectDemo(); } finally { setBusy(false); } }}
            className="shrink-0 rounded-[3px] border border-accent/60 px-2 py-0.5 font-medium text-accent hover:bg-accent/10 disabled:opacity-50">
            {busy ? "Loading…" : "Try the demo"}
          </button>
        </>
      )}
    </div>
  );
}

function Topbar({ onMenu }: { onMenu: () => void }) {
  const me = useMe();
  const series = useSeries();
  const qc = useQueryClient();
  const router = useRouter();
  const signedIn = me.data && me.data.kind !== "anonymous";
  const logout = async () => {
    await api.post("/auth/logout").catch(() => undefined);
    await qc.invalidateQueries();
    router.push("/login");
  };
  return (
    <header className="sticky top-0 z-30 flex h-12 items-center gap-3 border-b border-line bg-bg/75 px-4 backdrop-blur-md">
      <button type="button" onClick={onMenu} className="rounded p-1.5 text-ink-2 hover:bg-surface-3 lg:hidden" aria-label="Open navigation">
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden><path d="M4 7h16M4 12h16M4 17h16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
      </button>
      <div className="flex min-w-0 items-center gap-2 text-xs text-ink-3">
        <span className="inline-flex items-center gap-1.5">
          <span className={cx("pulse h-1.5 w-1.5 rounded-full", series.isError ? "bg-critical text-critical" : "bg-good text-good")} aria-hidden />
          <span className={series.isError ? "" : "hidden sm:inline"}>{series.isError ? "Server unreachable" : "Connected"}</span>
        </span>
      </div>
      <MfpStatus />
      <ResetClock />
      <div className="ml-auto flex items-center gap-2">
        {signedIn ? (
          <>
            <span className="hidden text-xs text-ink-2 sm:inline">{me.data?.email} <span className="text-ink-3">({me.data?.role})</span></span>
            <button type="button" onClick={logout} className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-ink-2 hover:text-ink">Sign out</button>
          </>
        ) : (
          <Link href="/login" className="whitespace-nowrap rounded-[3px] border border-line-strong px-3 py-1.5 text-xs font-medium text-ink-2 hover:border-accent/60 hover:text-accent-strong">Sign in</Link>
        )}
      </div>
    </header>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-60 shrink-0 border-r border-line bg-[#090b0f]/85 backdrop-blur-sm lg:block"><Sidebar /></aside>
      {open ? (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
          <button type="button" className="absolute inset-0 bg-black/60" aria-label="Close navigation" onClick={() => setOpen(false)} />
          <aside className="relative h-full w-64 border-r border-line bg-[#090b0f]"><Sidebar onNavigate={() => setOpen(false)} /></aside>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar onMenu={() => setOpen(true)} />
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-6">{children}</main>
      </div>
    </div>
  );
}
