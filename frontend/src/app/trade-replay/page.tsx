"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { LineChart, SERIES } from "@/components/charts";
import { Button, ErrorState, Field, Input, Notice, PageHeader, Panel, Provenance, Skeleton, Stat, Table } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { pct, usd } from "@/lib/format";
import { useMfp, useMfpConnection } from "@/lib/mfp";

interface Row {
  n: number; closed_at: number; day: string; market: string; side: string; r: number | null; net: number;
  actual_equity_rel: number | null; actual_risk: number | null; policy_risk: number | null; policy_reason: string;
  policy_equity_rel: number | null; edge_estimate_r: number; own_trades_known: number; assumed_trades: number;
}
interface Path { status: string; ended_at_trade: number | null; equity_rel: number; equity_usd: number; lowest_rel: number; median_risk: number | null; trades_risked: number }
interface Replay {
  trades: Row[]; actual: Path; policy: Path; difference_usd: number;
  rules: { target: number; drawdown: number; daily_loss: number | null; account_size: number };
  inputs: { assumed_win_rate: number; assumed_payoff: number; trades_per_day: number; policy_solves: number; unsized_trades: number };
  account: { environment: string; account_number: string | null; status: string | null };
}

const STATUS: Record<string, string> = {
  active: "still running",
  passed: "passed",
  breached_daily: "daily loss limit hit",
  breached_drawdown: "drawdown floor hit",
};
const tone = (s: string) => (s === "passed" ? "good" : s.startsWith("breached") ? "critical" : undefined);
const reasonText = (r: Row) =>
  r.policy_reason === "policy" ? "" : r.policy_reason === "stop: losing edge" ? "stop: edge so far loses" : r.policy_reason;

export default function TradeReplayPage() {
  const mfp = useMfpConnection();
  const { held, connectDemo } = useMfp();
  const [oneR, setOneR] = useState("");
  const [run, setRun] = useState(0);
  const [demoBusy, setDemoBusy] = useState(false);
  const go = mfp.connected || run > 0;
  const q = useQuery({
    queryKey: ["trade-replay", held?.token ?? null, run, oneR],
    enabled: go && mfp.ready,
    retry: false,
    staleTime: 60_000,
    queryFn: async () => api.post<Result<Replay>>("/risk/policy/replay", { api_key: await mfp.credential(), ...(oneR ? { risk_amount: Number(oneR) } : {}) }),
  });
  const res = q.data;
  const v = res?.value;

  return (
    <div>
      <PageHeader system="Your history, resized" title="Trade replay"
        lede="Your own closed trades, in order and with the same result in R, at the size Pajoru would have advised before each one. The policy only knows the trades that had closed by then." />

      <Panel className="mb-4" title="Account" subtitle="Read-only. With a connected account the replay starts on its own.">
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); setRun((n) => n + 1); }}>
          <Field label="API key" hint="Read Only is enough; fp_test_ keys reach sandbox accounts">
            <Input type="password" autoComplete="off" spellCheck={false} value={mfp.key} onChange={(e) => mfp.setKey(e.target.value)} placeholder={mfp.placeholder} className="w-80" />
          </Field>
          <Field label="1 R in USD (optional)" hint="for trades without a stop"><Input type="number" min={1} value={oneR} onChange={(e) => setOneR(e.target.value)} className="w-36" /></Field>
          <Button type="submit" variant="primary" disabled={!mfp.ready || q.isFetching}>{q.isFetching ? "Replaying…" : "Replay my trades"}</Button>
          {!held ? (
            <Button disabled={demoBusy} onClick={async () => { setDemoBusy(true); try { await connectDemo(); } finally { setDemoBusy(false); } }}>
              {demoBusy ? "Loading…" : "Use the demo account"}
            </Button>
          ) : null}
        </form>
      </Panel>

      {q.isFetching && !v ? <Skeleton h={320} /> : q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : v && res ? (
        <>
          <div className="mb-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
            <Stat label="What happened" value={usd(v.actual.equity_usd)} tone={tone(v.actual.status)}
              hint={`${STATUS[v.actual.status] ?? v.actual.status}${v.actual.ended_at_trade ? ` at trade ${v.actual.ended_at_trade}` : ""} · median risk ${pct(v.actual.median_risk, 2)}`} />
            <Stat label="At Pajoru's size" value={usd(v.policy.equity_usd)} tone={tone(v.policy.status)} status="simulated"
              hint={`${STATUS[v.policy.status] ?? v.policy.status}${v.policy.ended_at_trade ? ` at trade ${v.policy.ended_at_trade}` : ""} · median risk ${pct(v.policy.median_risk, 2)}`} />
            <Stat label="Difference" value={`${v.difference_usd >= 0 ? "+" : "−"}${usd(Math.abs(v.difference_usd))}`} tone={v.difference_usd >= 0 ? "good" : "critical"} status="simulated"
              hint="same trades, different size" />
            <Stat label="Trades risked" value={`${v.policy.trades_risked} of ${v.trades.length}`}
              hint={`the policy skipped or stopped on ${v.trades.length - v.policy.trades_risked}; deepest point ${pct(v.policy.lowest_rel, 1)} vs ${pct(v.actual.lowest_rel, 1)}`} />
          </div>

          <Panel className="mb-4" title="Equity, trade by trade" subtitle={`Against the starting balance of ${usd(v.rules.account_size)}. Target ${pct(v.rules.target, 0)}, drawdown floor −${pct(v.rules.drawdown, 0)}${v.rules.daily_loss ? `, daily limit ${pct(v.rules.daily_loss, 0)} from the start of each day` : ""}.`}
            actions={<span className="text-[11px] text-st-simulated">hypothetical</span>}>
            <LineChart height={300} xType="linear" xFormat={(x) => `#${Math.round(x)}`} yFormat={(y) => pct(y, 1)}
              series={[
                { id: "a", label: "What happened", points: [[0, 0], ...v.trades.filter((t) => t.actual_equity_rel !== null).map((t) => [t.n, t.actual_equity_rel as number] as [number, number])], color: "#9aa4b0" },
                { id: "p", label: "At Pajoru's size", points: [[0, 0], ...v.trades.filter((t) => t.policy_equity_rel !== null).map((t) => [t.n, t.policy_equity_rel as number] as [number, number])], color: SERIES[3] },
                { id: "t", label: "Target", points: [[0, v.rules.target], [v.trades.length, v.rules.target]], color: SERIES[5], dashed: true },
                { id: "f", label: "Drawdown floor", points: [[0, -v.rules.drawdown], [v.trades.length, -v.rules.drawdown]], color: "#eb6263", dashed: true },
              ]} />
          </Panel>

          <div className="mb-4"><Notice tone="simulated">
            Hypothetical: the same trades with the same result in R, at the risk the policy would have advised. It did not happen, and a different size can change fills and decisions.
            Before each trade the policy knew only the trades closed by then, topped up to 20 with an assumed {pct(v.inputs.assumed_win_rate, 0)} win rate and payoff {v.inputs.assumed_payoff};
            when that estimate lost money after costs it stopped, as the <Link href="/mission">Desk</Link> advises. Rules are checked at trade closes.
          </Notice></div>

          <Panel title="Trade by trade" subtitle="Your risk is the loss at the stop as a share of the starting balance.">
            <Table dense head={["#", "Day", "Market", "R", "Result", "Your risk", "Pajoru's risk", "Edge known so far", "You", "Pajoru"]}
              rows={v.trades.map((t) => [
                <span key="n" className="num">{t.n}</span>,
                <span key="d" className="num">{t.day.slice(5)}</span>,
                `${t.market} ${t.side}`,
                <span key="r" className={`num ${t.r === null ? "" : t.r >= 0 ? "text-good" : "text-critical"}`}>{t.r === null ? "—" : t.r.toFixed(2)}</span>,
                <span key="u" className="num">{usd(t.net)}</span>,
                <span key="ar" className="num">{pct(t.actual_risk, 2)}</span>,
                <span key="pr" className={`num ${t.policy_reason === "stop: losing edge" ? "text-critical" : "text-accent"}`}>{t.policy_risk === null ? "—" : pct(t.policy_risk, 2)}{reasonText(t) ? <span className="ml-1.5 font-sans text-[11px] text-ink-3">{reasonText(t)}</span> : null}</span>,
                <span key="e" className="num text-ink-3">{t.edge_estimate_r >= 0 ? "+" : ""}{t.edge_estimate_r.toFixed(2)} R <span className="font-sans text-[11px]">({t.own_trades_known} yours{t.assumed_trades ? ` + ${t.assumed_trades} assumed` : ""})</span></span>,
                <span key="ae" className="num">{t.actual_equity_rel === null ? "—" : pct(t.actual_equity_rel, 2)}</span>,
                <span key="pe" className="num">{t.policy_equity_rel === null ? "—" : pct(t.policy_equity_rel, 2)}</span>,
              ])} />
            <Provenance result={res} />
          </Panel>
        </>
      ) : !go ? (
        <p className="text-sm text-ink-3">Connect an account or use the demo account to replay its trades.</p>
      ) : null}
    </div>
  );
}
