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
  { href: "/trade-replay", title: "Trade replay", text: "Your own past trades at the size Pajoru would have advised, knowing only what you knew then." },
  { href: "/pass-map", title: "Pass map", text: "The win rate and payoff the rules ask for, and where your own trades put you on that map." },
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
      <section className="mb-10 grid gap-8 border-b border-line pb-10 pt-2 lg:grid-cols-[1.1fr_1fr] lg:items-center">
        <div>
          <p className="label mb-4 flex items-center gap-2"><span className="h-px w-6 bg-accent" aria-hidden />For MyFundedPerps evaluations</p>
          <h1 className="max-w-xl text-[34px] font-semibold leading-[1.04] tracking-[-0.04em] text-ink sm:text-[46px]">Know what to risk <span className="text-accent">before</span> the next trade.</h1>
          <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-ink-2">
            Pajoru reads a MyFundedPerps account through the official API, read-only, and answers the questions that decide an evaluation:
            how likely you are to hit today&apos;s loss limit, how much to risk on the next trade, and what win rate the rules actually require.
          </p>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            {mfp.held ? (
              <Link href="/mission" className="rounded-[3px] bg-accent px-4 py-2.5 text-sm font-semibold text-[#1a1206] shadow-[inset_0_1px_0_rgb(255_255_255/0.35),0_0_24px_-6px_rgb(242_181_68/0.6)] hover:bg-accent-strong">Open the desk</Link>
            ) : (
              <button type="button" disabled={demoBusy} onClick={async () => { setDemoBusy(true); try { await mfp.connectDemo(); router.push("/mission"); } finally { setDemoBusy(false); } }}
                className="rounded-[3px] bg-accent px-4 py-2.5 text-sm font-semibold text-[#1a1206] shadow-[inset_0_1px_0_rgb(255_255_255/0.35),0_0_24px_-6px_rgb(242_181_68/0.6)] hover:bg-accent-strong disabled:opacity-60">
                {demoBusy ? "Loading the demo…" : "Try the demo, no key needed"}
              </button>
            )}
            <Link href="/mission" className="rounded-[3px] border border-line-strong bg-surface/60 px-4 py-2.5 text-sm font-medium text-ink hover:border-accent/60">{mfp.held ? "Size the next trade" : "Connect my account"}</Link>
          </div>
          <p className="mt-5 max-w-xl border-l-2 border-accent/60 pl-3 text-[13.5px] leading-relaxed text-ink-2">
            <span className="text-ink">Before every order, one answer: GO, RESIZE or BLOCK.</span> The same pre-trade gate runs on the Desk, inside your bot and as an MCP tool your AI agent calls first.
          </p>
          {!mfp.held ? <p className="mt-2 text-xs text-ink-3">The demo replays a real MyFundedPerps sandbox account recorded on 29 November 2026; prices stay live.</p> : null}
          {model && c ? (
            <dl className="mt-9 grid max-w-xl grid-cols-3 gap-4 border-t border-line pt-5">
              <div><dt className="label">Situations tested</dt><dd className="num mt-1.5 text-2xl font-medium text-ink">{c.situations.toLocaleString("en-US")}</dd></div>
              <div><dt className="label">Brier score</dt><dd className="num mt-1.5 text-2xl font-medium text-ink">{model.brier.toFixed(3)}</dd></div>
              <div><dt className="label">AUC</dt><dd className="num mt-1.5 text-2xl font-medium text-ink">{model.auc?.toFixed(3) ?? "—"}</dd></div>
            </dl>
          ) : null}
        </div>
        <Panel title="Breach forecasts against what happened"
          subtitle={c ? `${c.situations.toLocaleString("en-US")} situations on ${c.data.symbols.length} Binance perpetuals, ${fromTo}, each scored only on data from before it. Dots on the diagonal are forecasts that came true as often as they said.` : "Out-of-sample calibration of the breach-risk model"}>
          {calib.isLoading ? <Skeleton h={300} /> : model ? <Reliability bins={model.reliability} /> : <p className="text-sm text-ink-3">No calibration report in this build.</p>}
        </Panel>
      </section>

      <section className="mb-8">
        <h2 className="label mb-3">Your account</h2>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          {ACCOUNT.map((s) => (
            <Link key={s.href} href={s.href} className="frame group flex flex-col rounded-[var(--radius-panel)] border border-line p-4 transition-colors hover:border-accent/50">
              <span className="flex items-center justify-between text-[15px] font-semibold text-ink group-hover:text-accent-strong">{s.title}<span aria-hidden className="num text-xs font-normal text-ink-3 transition group-hover:translate-x-0.5 group-hover:text-accent">→</span></span>
              <span className="mt-1.5 text-sm leading-relaxed text-ink-2">{s.text}</span>
            </Link>
          ))}
        </div>
      </section>

      <Guarantees />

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

const REPO = "https://github.com/ikermorote1-dev/Pajoru/blob/HEAD";
const NEVER = [
  { title: "Places an order", text: "Every call to MyFundedPerps is a GET. A read-only key is all it needs.", href: `${REPO}/docs/myfundedperps-api.md`, proof: "API guide, rule by rule" },
  { title: "Keeps your key", text: "Sent once, held in the server's memory behind an expiring token; never on disk, in logs or in the browser.", href: `${REPO}/docs/myfundedperps-api.md`, proof: "How keys are held" },
  { title: "Looks ahead", text: "Signals, replays and the trade replay are tested to give the same answer when the future is cut off.", href: `${REPO}/TESTING.md`, proof: "No look-ahead tests" },
  { title: "Hides a simulation", text: "Every figure carries its status: observed, calculated, estimated or simulated.", href: `${REPO}/TESTING.md`, proof: "What each suite checks" },
  { title: "Backs a losing edge", text: "When your trades lose after costs it says stop, not the bold bets that are the only maths left.", href: `${REPO}/CHANGELOG.md`, proof: "Changelog 0.14.0" },
];

/** What Pajoru never does, each with the place where it is checked. */
function Guarantees() {
  const rob = useQuery({ queryKey: ["policy-robustness"], queryFn: () => api.get<{ cells: Array<{ share_policy_at_least_fixed: number; gain: number }>; reps: number }>("/risk/policy/robustness"), staleTime: Infinity, retry: false });
  const r = rob.data;
  const total = r ? r.cells.length * r.reps : 0;
  const wins = r ? Math.round(r.cells.reduce((a, c) => a + c.share_policy_at_least_fixed * r.reps, 0)) : 0;
  return (
    <section className="mb-10">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="label">Pajoru never</h2>
        {r ? <p className="text-[12px] text-ink-3">Risk policy against the best fixed risk, edge estimated from 30–120 trades: never more than 1 point behind in <span className="num text-ink">{wins} of {total}</span> simulated histories.</p> : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        {NEVER.map((n) => (
          <div key={n.title} className="frame flex flex-col rounded-[var(--radius-panel)] border border-line p-4">
            <p className="text-[15px] font-semibold text-ink"><span className="mr-1.5 text-critical" aria-hidden>×</span>{n.title}</p>
            <p className="mt-1.5 flex-1 text-[13px] leading-relaxed text-ink-2">{n.text}</p>
            <a href={n.href} target="_blank" rel="noopener noreferrer" className="mt-3 text-[12px] text-accent hover:text-accent-strong">{n.proof} →</a>
          </div>
        ))}
      </div>
    </section>
  );
}
