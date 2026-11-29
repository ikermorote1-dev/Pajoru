"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Reliability } from "@/app/copilot/parts";
import { ErrorState, Panel, Skeleton, StatusBadge, StatusPill, Table } from "@/components/ui";
import { api, type EpistemicStatus } from "@/lib/api";
import type { CalibrationReport } from "@/lib/copilot";
import { num } from "@/lib/format";
import { useMfp } from "@/lib/mfp";
import { useSeries } from "@/lib/hooks";

interface MethodsResp { statuses: Record<EpistemicStatus, string>; methods: Array<{ id: string; name: string; system: string; status: EpistemicStatus; causal: boolean }> }
interface Status { status: string; database: { dialect: string; timescaledb: boolean }; version: string }

const ACCOUNT = [
  { href: "/mission", title: "Desk", text: "Equity, room to each floor, open positions and the chance of a breach before the reset, refreshed every five seconds." },
  { href: "/copilot", title: "Breach risk", text: "The same estimate step by step, with a check of any order before you place it and the largest size that keeps you under your limit." },
  { href: "/policy", title: "Risk policy", text: "What to risk on the next trade given your equity, today's result and the days left, solved exactly for your plan's rules." },
  { href: "/pass-map", title: "Pass map", text: "The win rate and payoff the rules ask for, and where your own trades put you on that map." },
];
const LAB = [
  { href: "/bot-lab", title: "Bot tester", text: "Tuned on old data, judged on new data, fees and swap included" },
  { href: "/quant", title: "Backtests", text: "Walk-forward tests with deflated Sharpe ratios" },
  { href: "/dna", title: "Volatility & regimes", text: "Volatility, regimes, shocks and seasonality" },
  { href: "/twin", title: "Correlations", text: "How markets move together, over time" },
  { href: "/time-machine", title: "Replay", text: "History bar by bar, nothing after the cursor" },
  { href: "/butterfly", title: "Scenarios", text: "Simulated alternative paths and their tails" },
];

export default function Home() {
  const mfp = useMfp();
  const router = useRouter();
  const [demoBusy, setDemoBusy] = useState(false);
  const series = useSeries();
  const calib = useQuery({ queryKey: ["copilot-calibration"], queryFn: () => api.get<CalibrationReport>("/risk/copilot/calibration"), retry: false, staleTime: Infinity });
  const methods = useQuery({ queryKey: ["methods"], queryFn: () => api.get<MethodsResp>("/methods"), staleTime: 3600_000 });
  const status = useQuery({ queryKey: ["control-status"], queryFn: () => api.get<Status>("/control/status"), refetchInterval: 30_000 });
  const items = series.data ?? [];
  const real = items.filter((s) => !s.synthetic);
  const bars = items.reduce((a, s) => a + (s.rows ?? 0), 0);
  const c = calib.data;
  const model = c?.scores.copilot;
  const fromTo = c ? `${new Date(c.data.first_minute).toISOString().slice(0, 7)} to ${new Date(c.data.last_minute).toISOString().slice(0, 7)}` : "";

  return (
    <div>
      <section className="mb-8 grid gap-6 border-b border-line pb-8 lg:grid-cols-[1.1fr_1fr] lg:items-center">
        <div>
          <h1 className="max-w-xl text-[28px] font-semibold leading-[1.15] tracking-[-0.02em] text-ink sm:text-[34px]">Risk tools for prop&#8209;firm evaluations</h1>
          <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-ink-2">
            Pajoru reads a MyFundedPerps account through the official API, read-only, and answers the questions that decide an evaluation:
            how likely you are to hit today&apos;s loss limit, how much to risk on the next trade, and what win rate the rules actually require.
          </p>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            {mfp.held ? (
              <Link href="/mission" className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-[#1a1408] hover:bg-accent-strong">Open the desk</Link>
            ) : (
              <button type="button" disabled={demoBusy} onClick={async () => { setDemoBusy(true); try { await mfp.connectDemo(); router.push("/mission"); } finally { setDemoBusy(false); } }}
                className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-[#1a1408] hover:bg-accent-strong disabled:opacity-60">
                {demoBusy ? "Loading the demo…" : "Try the demo, no key needed"}
              </button>
            )}
            <Link href="/mission" className="rounded-md border border-line-strong px-4 py-2 text-sm font-medium text-ink hover:border-accent/60">{mfp.held ? "Size the next trade" : "Connect my account"}</Link>
          </div>
          {!mfp.held ? <p className="mt-2 text-xs text-ink-3">The demo replays a real MyFundedPerps sandbox account recorded on 29 November 2026; prices stay live.</p> : null}
          {model && c ? (
            <dl className="mt-8 grid max-w-xl grid-cols-3 gap-4 border-t border-line pt-5">
              <div><dt className="text-xs text-ink-3">Situations tested</dt><dd className="num mt-1 text-xl font-semibold text-ink">{c.situations.toLocaleString("en-US")}</dd></div>
              <div><dt className="text-xs text-ink-3">Brier score</dt><dd className="num mt-1 text-xl font-semibold text-ink">{model.brier.toFixed(3)}</dd></div>
              <div><dt className="text-xs text-ink-3">AUC</dt><dd className="num mt-1 text-xl font-semibold text-ink">{model.auc?.toFixed(3) ?? "—"}</dd></div>
            </dl>
          ) : null}
        </div>
        <Panel title="Breach forecasts against what happened"
          subtitle={c ? `${c.situations.toLocaleString("en-US")} situations on ${c.data.symbols.length} Binance perpetuals, ${fromTo}, each scored only on data from before it. Dots on the diagonal are forecasts that came true as often as they said.` : "Out-of-sample calibration of the breach-risk model"}>
          {calib.isLoading ? <Skeleton h={300} /> : model ? <Reliability bins={model.reliability} /> : <p className="text-sm text-ink-3">No calibration report in this build.</p>}
        </Panel>
      </section>

      <section className="mb-8">
        <h2 className="mb-3 text-sm font-semibold text-ink">Your account</h2>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {ACCOUNT.map((s) => (
            <Link key={s.href} href={s.href} className="group flex flex-col rounded-[var(--radius-panel)] border border-line bg-surface p-4 transition-colors hover:border-accent/60">
              <span className="text-[15px] font-semibold text-ink group-hover:text-accent-strong">{s.title}</span>
              <span className="mt-1.5 text-sm leading-relaxed text-ink-2">{s.text}</span>
            </Link>
          ))}
        </div>
      </section>

      <section className="mb-8">
        <h2 className="mb-3 text-sm font-semibold text-ink">Strategies and markets</h2>
        <div className="grid gap-x-6 rounded-[var(--radius-panel)] border border-line bg-surface md:grid-cols-2 xl:grid-cols-3">
          {LAB.map((s) => (
            <Link key={s.href} href={s.href} className="group border-b border-line px-4 py-3 last:border-b-0 md:[&:nth-last-child(-n+2)]:border-b-0 xl:[&:nth-last-child(-n+3)]:border-b-0">
              <span className="text-sm font-medium text-ink group-hover:text-accent-strong">{s.title}</span>
              <span className="block text-xs text-ink-3">{s.text}</span>
            </Link>
          ))}
        </div>
      </section>

      <div className="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
        <Panel title="Market data on this server"
          subtitle={series.data ? `${items.length} series, ${real.length} real, ${num(bars, 0)} bars` : undefined}
          actions={status.data ? <span className="text-xs text-ink-3"><span className={status.data.status === "ok" ? "text-good" : "text-warning"}>●</span> {status.data.status === "ok" ? "healthy" : status.data.status} · {status.data.database.dialect} · {status.data.version}</span> : null}>
          {series.isLoading ? <Skeleton h={200} /> : series.isError ? <ErrorState error={series.error} /> : items.length === 0 ? (
            <p className="text-sm text-ink-3">No data yet. Run <code className="font-mono">nexus demo --real</code> to download Binance archives with verified checksums.</p>
          ) : (
            <Table dense head={["Market", "Source", "Bars", "From", "To", "Quality"]} rows={[...real, ...items.filter((s) => s.synthetic)].slice(0, 8).map((s) => [
              <span key="s" className="text-ink">{s.symbol}{s.synthetic ? <span className="ml-1.5 text-[11px] text-warning">synthetic</span> : null}</span>,
              s.provider, s.resolution, s.first?.slice(0, 10) ?? "—", s.last?.slice(0, 10) ?? "—",
              s.quality_score === null ? "—" : <StatusPill key="q" tone={s.quality_score >= 95 ? "good" : s.quality_score >= 80 ? "warning" : "critical"}>{s.quality_score}</StatusPill>,
            ])} />
          )}
        </Panel>
        <Panel title="How numbers are labelled" subtitle="Every figure in Pajoru carries one of these labels">
          {methods.isLoading ? <Skeleton h={160} /> : methods.isError ? <ErrorState error={methods.error} /> : (
            <ul className="space-y-2.5">
              {Object.entries(methods.data?.statuses ?? {}).map(([k, v]) => (
                <li key={k} className="grid grid-cols-[6.5rem_1fr] items-start gap-2 text-sm"><StatusBadge status={k as EpistemicStatus} /><span className="text-ink-2">{v}</span></li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </div>
  );
}
