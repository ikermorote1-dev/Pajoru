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

          <div className="mb-4 grid gap-4 xl:grid-cols-[1.4fr_1fr]">
            <Breakdown v={v} />
            <Panel title="Your biggest risks" subtitle="The loss at the stop as a share of the starting balance.">
              <BiggestRisks v={v} />
            </Panel>
          </div>

          <div className="mb-4"><Notice tone="simulated">
            Hypothetical: the same trades with the same result in R, at the risk the policy would have advised. It did not happen, and a different size can change fills and decisions.
            Before each trade the policy knew only the trades closed by then, topped up to 20 with an assumed {pct(v.inputs.assumed_win_rate, 0)} win rate and payoff {v.inputs.assumed_payoff};
            when that estimate lost money after costs it stopped, as the <Link href="/mission">Desk</Link> advises. Rules are checked at trade closes.
          </Notice></div>

          <Panel title="Trade by trade" subtitle="Your risk is the loss at the stop as a share of the starting balance."
            actions={<Button size="sm" onClick={() => downloadCsv(v)}>Download CSV</Button>}>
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

/** Where the dollar difference comes from: each trade's result at Pajoru's size minus what it actually made. */
function Breakdown({ v }: { v: Replay }) {
  const start = v.rules.account_size;
  const groups = new Map<string, { label: string; hint: string; n: number; usd: number }>([
    ["avoided", { label: "Losses avoided by stopping", hint: "losing trades the policy did not take", n: 0, usd: 0 }],
    ["missed", { label: "Wins missed by stopping", hint: "winning trades the policy did not take", n: 0, usd: 0 }],
    ["smaller", { label: "Smaller size than yours", hint: "same trade, less risk", n: 0, usd: 0 }],
    ["larger", { label: "Larger size than yours", hint: "same trade, more risk", n: 0, usd: 0 }],
    ["ended", { label: "After one of the two runs ended", hint: "passed or hit a floor", n: 0, usd: 0 }],
  ]);
  for (const t of v.trades) {
    const actualOn = t.actual_equity_rel !== null;
    const policyOn = t.policy_equity_rel !== null && t.policy_risk !== null;
    const pol = policyOn && t.r !== null ? (t.policy_risk as number) * t.r * start : 0;
    const act = actualOn ? t.net : 0;
    const d = pol - act;
    if (Math.abs(d) < 0.005) continue;
    const key = !actualOn || !policyOn ? "ended"
      : t.policy_risk === 0 ? (t.net < 0 ? "avoided" : "missed")
      : (t.policy_risk as number) < (t.actual_risk ?? 0) ? "smaller" : "larger";
    const g = groups.get(key)!;
    g.n += 1;
    g.usd += d;
  }
  const rows = [...groups.values()].filter((g) => g.n > 0);
  const total = rows.reduce((a, g) => a + g.usd, 0);
  const signed = (x: number) => `${x >= 0 ? "+" : "−"}${usd(Math.abs(x))}`;
  return (
    <Panel title="Where the difference comes from" subtitle="Each trade's result at Pajoru's size minus what it actually made, grouped by why they differ.">
      <Table dense head={["Why", "Trades", "Difference"]} rows={[
        ...rows.map((g) => [
          <span key="l"><span className="text-ink">{g.label}</span> <span className="text-[11px] text-ink-3">{g.hint}</span></span>,
          <span key="n" className="num">{g.n}</span>,
          <span key="u" className={`num ${g.usd >= 0 ? "text-good" : "text-critical"}`}>{signed(g.usd)}</span>,
        ]),
        [<span key="t" className="font-medium text-ink">Total</span>, "", <span key="tu" className={`num font-medium ${total >= 0 ? "text-good" : "text-critical"}`}>{signed(total)}</span>],
      ]} />
    </Panel>
  );
}

function BiggestRisks({ v }: { v: Replay }) {
  const yours = v.trades.filter((t) => t.actual_risk !== null).sort((a, b) => (b.actual_risk as number) - (a.actual_risk as number));
  const top = yours[0];
  const policyMax = Math.max(0, ...v.trades.map((t) => t.policy_risk ?? 0));
  const daily = v.rules.daily_loss;
  return (
    <div className="space-y-3 text-sm">
      <div className="grid grid-cols-2 gap-3">
        <div><p className="label">Your largest</p><p className="num mt-1 text-2xl text-ink">{pct(top?.actual_risk, 2)}</p>
          <p className="text-[11.5px] text-ink-3">{top ? `trade ${top.n}, ${top.market} ${top.side}` : "—"}</p></div>
        <div><p className="label">Pajoru&apos;s largest</p><p className="num mt-1 text-2xl text-accent">{pct(policyMax, 2)}</p>
          <p className="text-[11.5px] text-ink-3">never more than the policy&apos;s top level, 3%</p></div>
      </div>
      {top?.actual_risk && daily ? (
        <p className="text-[12.5px] leading-relaxed text-ink-2">
          Your largest trade risked <span className="num text-ink">{Math.round(((top.actual_risk as number) / daily) * 100)}%</span> of the daily loss limit on its own.
          {" "}{yours.filter((t) => (t.actual_risk as number) > policyMax && policyMax > 0).length} of your {yours.length} trades risked more than Pajoru ever would have.
        </p>
      ) : null}
    </div>
  );
}

function downloadCsv(v: Replay) {
  const head = ["n", "day", "market", "side", "r", "net_usd", "your_risk", "pajoru_risk", "pajoru_reason", "edge_known_r", "own_trades_known", "assumed_trades", "your_equity_rel", "pajoru_equity_rel"];
  const cell = (x: unknown) => (x === null || x === undefined ? "" : typeof x === "string" && /[",\n]/.test(x) ? `"${x.replace(/"/g, '""')}"` : String(x));
  const lines = [head.join(","), ...v.trades.map((t) => [t.n, t.day, t.market, t.side, t.r, t.net, t.actual_risk, t.policy_risk, t.policy_reason, t.edge_estimate_r, t.own_trades_known, t.assumed_trades, t.actual_equity_rel, t.policy_equity_rel].map(cell).join(","))];
  const url = URL.createObjectURL(new Blob([`# Pajoru trade replay (hypothetical: same trades, policy size)\n${lines.join("\n")}\n`], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "pajoru-trade-replay.csv";
  a.click();
  URL.revokeObjectURL(url);
}
