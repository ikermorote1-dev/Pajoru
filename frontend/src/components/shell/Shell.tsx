"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useMe, useSeries } from "@/lib/hooks";
import { cx } from "@/components/ui";
import { useMfp } from "@/lib/mfp";
import { NAV } from "./nav";

function Logo() {
  return (
    <Link href="/" className="block px-2 leading-none" aria-label="Pajoru home">
      <span className="text-[17px] font-semibold tracking-[-0.015em] text-ink">Pajoru</span>
    </Link>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-5 overflow-y-auto px-3 py-5">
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
                    className={cx("block rounded px-2 py-1.5 text-[13px] transition",
                      active ? "bg-surface-3 font-medium text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink")}>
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
            <p className="mb-1 px-2 text-xs font-medium text-ink-3">{g.group}</p>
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
          <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", recorded ? "bg-warning" : "bg-good")} aria-hidden />
          <span className="truncate text-ink-2">
            {recorded ? <>Demo · recorded sandbox account, {recorded} UTC</> : <>MyFundedPerps {held.environment} account connected</>}
          </span>
          <button type="button" onClick={disconnect} className="shrink-0 rounded px-1.5 py-0.5 text-ink-3 hover:bg-surface-3 hover:text-ink">{recorded ? "Exit demo" : "Disconnect"}</button>
        </>
      ) : (
        <>
          <span className="hidden text-ink-3 sm:inline">No account connected</span>
          <button type="button" disabled={busy} onClick={async () => { setBusy(true); try { await connectDemo(); } finally { setBusy(false); } }}
            className="shrink-0 rounded-md border border-accent/60 px-2 py-0.5 font-medium text-accent hover:bg-accent/10 disabled:opacity-50">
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
    <header className="sticky top-0 z-30 flex h-12 items-center gap-3 border-b border-line bg-bg px-4">
      <button type="button" onClick={onMenu} className="rounded p-1.5 text-ink-2 hover:bg-surface-3 lg:hidden" aria-label="Open navigation">
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden><path d="M4 7h16M4 12h16M4 17h16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
      </button>
      <div className="flex min-w-0 items-center gap-2 text-xs text-ink-3">
        <span className="inline-flex items-center gap-1.5">
          <span className={cx("h-1.5 w-1.5 rounded-full", series.isError ? "bg-critical" : "bg-good")} aria-hidden />
          {series.isError ? "Server unreachable" : "Connected"}
        </span>
      </div>
      <MfpStatus />
      <div className="ml-auto flex items-center gap-2">
        {signedIn ? (
          <>
            <span className="hidden text-xs text-ink-2 sm:inline">{me.data?.email} <span className="text-ink-3">({me.data?.role})</span></span>
            <button type="button" onClick={logout} className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-ink-2 hover:text-ink">Sign out</button>
          </>
        ) : (
          <Link href="/login" className="rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-[#1a1408] hover:bg-accent-strong">Sign in</Link>
        )}
      </div>
    </header>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-60 shrink-0 border-r border-line bg-[#131416]/90 lg:block"><Sidebar /></aside>
      {open ? (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
          <button type="button" className="absolute inset-0 bg-black/60" aria-label="Close navigation" onClick={() => setOpen(false)} />
          <aside className="relative h-full w-64 border-r border-line bg-[#131416]"><Sidebar onNavigate={() => setOpen(false)} /></aside>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar onMenu={() => setOpen(true)} />
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-6">{children}</main>
      </div>
    </div>
  );
}
