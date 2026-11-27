"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useMe, useSeries } from "@/lib/hooks";
import { cx } from "@/components/ui";
import { NAV } from "./nav";

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5 px-2" aria-label="NEXUS Ω home">
      <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden>
        <defs><linearGradient id="lg" x1="0" x2="1" y1="0" y2="1"><stop offset="0" stopColor="#67e8f9" /><stop offset="1" stopColor="#338ced" /></linearGradient></defs>
        <circle cx="16" cy="16" r="14" fill="none" stroke="url(#lg)" strokeWidth="1.5" />
        <path d="M9 22.5h4.2v-1.6a6.2 6.2 0 1 1 5.6 0v1.6H23" fill="none" stroke="url(#lg)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="leading-none">
        <span className="block text-[13px] font-semibold tracking-[0.2em] text-ink">NEXUS Ω</span>
        <span className="block text-[10px] tracking-wide text-ink-3">Financial Intelligence Engine</span>
      </span>
    </Link>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const path = usePathname();
  return (
    <nav aria-label="Systems" className="flex h-full flex-col gap-5 overflow-y-auto px-3 py-5">
      <Logo />
      {NAV.map((g) => (
        <div key={g.group}>
          <p className="mb-1.5 px-2 font-mono text-[10px] tracking-[0.2em] text-ink-3 uppercase">{g.group}</p>
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = path === it.href || path.startsWith(`${it.href}/`);
              return (
                <li key={it.href}>
                  <Link href={it.href} onClick={onNavigate} aria-current={active ? "page" : undefined}
                    className={cx("group flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[13px] transition",
                      active ? "bg-accent/10 text-accent-strong" : "text-ink-2 hover:bg-surface-3 hover:text-ink")}>
                    <span className={cx("font-mono text-[10px]", active ? "text-accent" : "text-ink-3")}>{it.code}</span>
                    <span>{it.label}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      <p className="mt-auto px-2 text-[10px] leading-relaxed text-ink-3">
        Research platform. Simulations are not forecasts. Nothing here is investment advice.
      </p>
      <p className="mt-2 px-2 text-[10px] leading-relaxed text-ink-3">
        Price charts: <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" className="underline decoration-line-strong hover:text-ink-2">TradingView Lightweight Charts™</a>, Copyright © TradingView, Inc.
      </p>
    </nav>
  );
}

function Topbar({ onMenu }: { onMenu: () => void }) {
  const me = useMe();
  const series = useSeries();
  const qc = useQueryClient();
  const router = useRouter();
  const real = series.data?.filter((s) => !s.synthetic).length ?? 0;
  const synth = series.data?.filter((s) => s.synthetic).length ?? 0;
  const signedIn = me.data && me.data.kind !== "anonymous";
  const logout = async () => {
    await api.post("/auth/logout").catch(() => undefined);
    await qc.invalidateQueries();
    router.push("/login");
  };
  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-bg/80 px-4 backdrop-blur-md">
      <button type="button" onClick={onMenu} className="rounded p-1.5 text-ink-2 hover:bg-surface-3 lg:hidden" aria-label="Open navigation">
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden><path d="M4 7h16M4 12h16M4 17h16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
      </button>
      <div className="flex min-w-0 items-center gap-2 text-xs text-ink-3">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2 py-0.5">
          <span className={cx("h-1.5 w-1.5 rounded-full", series.isError ? "bg-critical" : "bg-good")} aria-hidden />
          {series.isError ? "API unreachable" : "API online"}
        </span>
        <span className="hidden sm:inline">{real} real · {synth} synthetic series</span>
      </div>
      <div className="ml-auto flex items-center gap-2">
        {signedIn ? (
          <>
            <span className="hidden text-xs text-ink-2 sm:inline">{me.data?.email} <span className="text-ink-3">({me.data?.role})</span></span>
            <button type="button" onClick={logout} className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-ink-2 hover:text-ink">Sign out</button>
          </>
        ) : (
          <Link href="/login" className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-[#04111d] hover:bg-accent-strong">Sign in</Link>
        )}
      </div>
    </header>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-60 shrink-0 border-r border-line bg-[#070d1a]/90 lg:block"><Sidebar /></aside>
      {open ? (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
          <button type="button" className="absolute inset-0 bg-black/60" aria-label="Close navigation" onClick={() => setOpen(false)} />
          <aside className="relative h-full w-64 border-r border-line bg-[#070d1a]"><Sidebar onNavigate={() => setOpen(false)} /></aside>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar onMenu={() => setOpen(true)} />
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-6">{children}</main>
      </div>
    </div>
  );
}
