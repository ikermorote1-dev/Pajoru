"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState, useSyncExternalStore } from "react";
import { LAYER_LABEL, type Layer, PassMap, type PassMapData } from "@/components/charts/PassMap";
import { Button, EmptyState, ErrorState, Field, Grid, Input, Notice, PageHeader, Panel, Provenance, Select, Skeleton, Stat, Table, Tabs, TextArea } from "@/components/ui";
import { api, type Result } from "@/lib/api";
import { pct } from "@/lib/format";
import { type BotHandoff, parseBot, readBotRaw } from "@/lib/handoff";

interface Sim { p_pass: number; ci95: [number, number]; p_fail_daily: number; p_fail_drawdown: number; median_days_to_pass: number | null; n_paths: number }
interface Position {
  source: string; trades: number | null; unavailable?: string; win_rate: number; payoff: number; inside_grid: boolean;
  expectancy_per_trade: number; breakeven_win_rate: number; p_pass_two_outcome: Sim; p_pass_own_trades?: Sim;
  needed_win_rate: number | null; needed_win_rate_at_grid_edge: boolean; needed_payoff: number | null; margin_over_breakeven: number | null;
  average_loss_r?: number; mean_r?: number; cloud?: Array<[number, number]>;
  cloud_summary?: { resamples: number; undefined: number; share_in_passing_zone: number | null; share_positive_expectancy: number | null; mean_p_pass: number | null; share_outside_map: number | null; win_rate_ci95: [number, number] | null; payoff_ci95: [number, number] | null };
}
interface MapValue extends PassMapData {
  cost_per_trade_r: number; costs_in_trades: boolean; n_paths_per_cell: number; disclaimer: string;
  inputs: { risk_per_trade: number; trades_per_day: number; hold_hours: number; max_days: number };
  params: Record<string, number | string | null | boolean>;
  position: Position | null;
  account?: { environment: string; account_number: string | null; trades: number; trades_per_day: number | null; r_basis_without_stop: string };
}
interface Profile { id: string; name: string }
type Source = "none" | "manual" | "mfp" | "bot" | "paste";
const SOURCE_LABEL: Record<Source, string> = { none: "No position", manual: "Type my numbers", mfp: "My MyFundedPerps account", bot: "A Bot Lab bot", paste: "Paste R-multiples" };

const pts = (v: number) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)} pts`;

const noSubscribe = () => () => {};
const cameFromBotLab = () => new URLSearchParams(window.location.search).get("from") === "bot-lab";

export default function PassMapPage() {
  // sessionStorage and the URL exist only in the browser: the server renders without a bot, and the view
  // remounts with the bot's settings once the client snapshot is read.
  const raw = useSyncExternalStore(noSubscribe, readBotRaw, () => null);
  const fromBot = useSyncExternalStore(noSubscribe, cameFromBotLab, () => false);
  const bot = useMemo(() => parseBot(raw), [raw]);
  return <PassMapView key={`${fromBot}-${raw?.length ?? 0}`} bot={bot} fromBot={fromBot && bot !== null} />;
}

function PassMapView({ bot, fromBot }: { bot: BotHandoff | null; fromBot: boolean }) {
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: async () => (await api.get<{ items: Profile[] }>("/risk/profiles")).items });
  const [profile, setProfile] = useState(fromBot && bot ? bot.profile : "mfp-signature");
  const [size, setSize] = useState(fromBot && bot ? bot.size : 100_000);
  const [riskPct, setRiskPct] = useState(fromBot && bot ? bot.riskPct : 0.5);
  const [tpd, setTpd] = useState(fromBot && bot?.tradesPerDay ? Number(bot.tradesPerDay.toFixed(2)) : 3);
  const [stopPct, setStopPct] = useState(1);
  const [hold, setHold] = useState(fromBot && bot?.holdHours != null ? Number(bot.holdHours.toFixed(1)) : 4);
  const [target, setTarget] = useState(50);
  const [days, setDays] = useState(90);
  const [layer, setLayer] = useState<Layer>("p_pass");
  const [source, setSource] = useState<Source>(fromBot ? "bot" : "manual");
  const [win, setWin] = useState(42);
  const [payoff, setPayoff] = useState(1.8);
  const [key, setKey] = useState("");
  const [oneR, setOneR] = useState("");
  const [paste, setPaste] = useState("");
  const [costsIn, setCostsIn] = useState(true);

  const pasted = paste.split(/[\s,;]+/).filter(Boolean).map(Number).filter((x) => Number.isFinite(x));
  const keyOk = /^fp_(test|live)_\S+$/.test(key.trim());
  const costsInside = source === "mfp" || source === "bot" || (source === "paste" && costsIn);
  const ready = source === "mfp" ? keyOk : source === "paste" ? pasted.length > 0 : source === "bot" ? !!bot : true;

  const run = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        profile_id: profile, account_size: size, risk_per_trade: riskPct / 100, trades_per_day: tpd,
        stop_distance_pct: stopPct / 100, hold_hours: hold, target_p_pass: target / 100, max_days: days,
      };
      if (source === "manual") body.position = { win_rate: win / 100, payoff };
      if (source === "paste") body.position = { r_multiples: pasted, costs_in_trades: costsIn, source: "pasted" };
      if (source === "bot" && bot) body.position = { r_multiples: bot.r, costs_in_trades: true, source: "bot_lab" };
      if (source === "mfp") body.mfp = { api_key: key.trim(), ...(oneR ? { risk_amount: Number(oneR) } : {}) };
      return api.post<Result<MapValue>>("/risk/pass-map", body);
    },
  });
  const v = run.data?.value;
  const pos = v?.position && !v.position.unavailable ? v.position : null;
  const label = source === "bot" ? "Bot" : source === "mfp" ? "You (account)" : "You";

  return (
    <div>
      <PageHeader system="System 06b · Pass Map" title="How good do you need to be to pass?"
        lede="Every square is a simulated evaluation under your plan's rules: hundreds of accounts per square, trading day by day, with the daily-loss and drawdown checks after every trade. Bright squares pass. The dashed line is where a strategy stops losing money after costs; the solid line is where the odds reach your target. Put yourself on the map with your MyFundedPerps trades or a Bot Lab bot." />

      <Panel className="mb-4" title="Rules and trading" subtitle={source === "mfp" ? "With a MyFundedPerps account the rules and trades per day come from the account itself." : "1 unit on the map is the risk per trade: a losing trade loses it, a winning trade gains the payoff."}>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Field label="Evaluation rules"><Select value={profile} onChange={(e) => setProfile(e.target.value)} disabled={source === "mfp"}>{(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field label="Account size (USD)"><Input type="number" min={1000} step={1000} value={size} onChange={(e) => setSize(Number(e.target.value))} disabled={source === "mfp"} /></Field>
          <Field label="Risk per trade %" hint="what an average losing trade costs"><Input type="number" min={0.05} max={10} step={0.05} value={riskPct} onChange={(e) => setRiskPct(Number(e.target.value))} /></Field>
          <Field label="Trades per day"><Input type="number" min={0.1} max={100} step={0.5} value={tpd} onChange={(e) => setTpd(Number(e.target.value))} disabled={source === "mfp"} /></Field>
          <Field label="Stop distance %" hint={costsInside ? "not used: costs are inside the trades" : "sets the position size, so the commission"}><Input type="number" min={0.05} max={50} step={0.05} value={stopPct} onChange={(e) => setStopPct(Number(e.target.value))} disabled={costsInside} /></Field>
          <Field label="Average hold (hours)" hint={costsInside ? "not used: costs are inside the trades" : "for the swap"}><Input type="number" min={0} max={8760} step={1} value={hold} onChange={(e) => setHold(Number(e.target.value))} disabled={costsInside} /></Field>
          <Field label="Target chance of passing %"><Input type="number" min={5} max={95} step={5} value={target} onChange={(e) => setTarget(Number(e.target.value))} /></Field>
          <Field label="Trading days simulated" hint="no time limit on MyFundedPerps; later passes count as unresolved"><Input type="number" min={5} max={365} step={5} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
        </div>
      </Panel>

      <Panel className="mb-4" title="Your position on the map">
        <Tabs tabs={(Object.keys(SOURCE_LABEL) as Source[]).filter((s) => s !== "bot" || bot).map((id) => ({ id, label: SOURCE_LABEL[id] }))} value={source} onChange={setSource} />
        <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (ready) run.mutate(); }}>
          {source === "manual" ? (
            <>
              <Field label="Win rate %" hint="share of winning trades"><Input type="number" min={1} max={99} step={1} value={win} onChange={(e) => setWin(Number(e.target.value))} /></Field>
              <Field label="Payoff" hint="average win ÷ average loss"><Input type="number" min={0.1} max={50} step={0.1} value={payoff} onChange={(e) => setPayoff(Number(e.target.value))} /></Field>
            </>
          ) : null}
          {source === "mfp" ? (
            <>
              <Field label="API key" hint="Read Only is enough. Used for this request only, never stored or logged.">
                <Input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} placeholder="fp_test_… or fp_live_…" className="w-80" />
              </Field>
              <Field label="1 R in USD (optional)" hint="for trades without a stop"><Input type="number" min={1} value={oneR} onChange={(e) => setOneR(e.target.value)} className="w-36" /></Field>
            </>
          ) : null}
          {source === "bot" && bot ? (
            <p className="text-sm text-ink-2"><span className="font-medium text-ink">{bot.label}</span> · {bot.r.length} test-period trades{bot.tradesPerDay ? ` · ${bot.tradesPerDay.toFixed(2)} per day` : ""} · costs already included</p>
          ) : null}
          {source === "paste" ? (
            <>
              <Field label="R-multiples, one per trade" hint="e.g. 2, -1, -1, 1.5 … at least 10 trades">
                <TextArea rows={3} value={paste} onChange={(e) => setPaste(e.target.value)} className="w-96" placeholder="2.1, -1, -1, 0.4, -1, 2 …" />
              </Field>
              <label className="flex items-center gap-2 pb-2 text-xs text-ink-2"><input type="checkbox" checked={costsIn} onChange={(e) => setCostsIn(e.target.checked)} /> Commission and swap already included</label>
            </>
          ) : null}
          <Button type="submit" variant="primary" disabled={!ready || run.isPending}>{run.isPending ? "Simulating…" : "Draw the map"}</Button>
        </form>
      </Panel>

      {run.isError ? <ErrorState error={run.error} /> : null}
      {run.isPending ? <Skeleton h={480} /> : !v ? (
        <EmptyState title="Choose your rules and draw the map" detail="About 300 000 simulated evaluations, a few seconds. Then compare where you are with where the rules start letting traders through." />
      ) : (
        <>
          {v.position?.unavailable ? <div className="mb-4"><Notice tone="warning">No position drawn: {v.position.unavailable}. The map itself is below.</Notice></div> : null}
          {v.account ? <p className="mb-3 text-xs text-ink-3">Account {v.account.account_number} ({v.account.environment}) · {v.account.trades} closed trades · rules taken from the account</p> : null}
          {pos ? (
            <Grid cols={4} className="mb-4">
              <Stat label="Your chance of passing" status="simulated" value={pct(pos.p_pass_two_outcome.p_pass, 0)}
                hint={`95 % CI ${pct(pos.p_pass_two_outcome.ci95[0], 0)}–${pct(pos.p_pass_two_outcome.ci95[1], 0)} · win rate ${pct(pos.win_rate, 0)}, payoff ${pos.payoff.toFixed(2)}`} />
              <Stat label="With your own trades" status="simulated" value={pos.p_pass_own_trades ? pct(pos.p_pass_own_trades.p_pass, 0) : "—"}
                hint={pos.p_pass_own_trades ? "your real R-multiples resampled, not just two numbers" : pos.trades === null ? "needs a list of trades" : "needs 20 trades or more"} />
              <Stat label={`Win rate needed for ${target} %`} status="simulated" tone={pos.needed_win_rate !== null && pos.needed_win_rate > pos.win_rate ? "warning" : "good"}
                value={pos.needed_win_rate === null ? "off the map" : `${pos.needed_win_rate_at_grid_edge ? "≤ " : ""}${pct(pos.needed_win_rate, 1)}`}
                hint={pos.needed_win_rate === null ? "no win rate on the map reaches the target at your payoff" : `you have ${pct(pos.win_rate, 1)} (${pts(pos.win_rate - pos.needed_win_rate)}) · break-even is ${pct(pos.breakeven_win_rate, 1)}`} />
              {pos.cloud_summary ? (
                <Stat label="Resamples in the passing zone" status="estimated" value={pct(pos.cloud_summary.share_in_passing_zone, 0)}
                  hint={`${pct(pos.cloud_summary.share_positive_expectancy, 0)} of ${pos.cloud_summary.resamples} resamples make money after costs · ${pos.trades} trades`} />
              ) : (
                <Stat label="Expectancy per trade" status="calculated" tone={pos.expectancy_per_trade > 0 ? "good" : "critical"} value={`${pos.expectancy_per_trade > 0 ? "+" : ""}${pos.expectancy_per_trade.toFixed(3)} units`} hint="win rate × payoff − loss rate − costs" />
              )}
            </Grid>
          ) : null}
          <div className="mb-4 grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <Panel title="Pass Map" subtitle={`${v.n_paths_per_cell} simulated evaluations per square · ${v.inputs.max_days} trading days · risk ${pct(v.inputs.risk_per_trade, 2)} · ${v.inputs.trades_per_day} trades/day`}
              actions={<Select aria-label="Colour by" value={layer} onChange={(e) => setLayer(e.target.value as Layer)}>{(Object.keys(LAYER_LABEL) as Layer[]).map((l) => <option key={l} value={l}>{LAYER_LABEL[l]}</option>)}</Select>}>
              <PassMap data={v} layer={layer} point={pos ? { win_rate: pos.win_rate, payoff: pos.payoff, label, cloud: pos.cloud, needed_win_rate: pos.needed_win_rate, needed_payoff: pos.needed_payoff } : null} />
              <p className="mt-2 text-[11px] text-st-simulated">{v.disclaimer}</p>
              {run.data ? <Provenance result={run.data} /> : null}
            </Panel>
            <Panel title="What the rules demand" subtitle={`Win rate needed for a ${target} % chance, at each payoff. The margin is what the evaluation asks beyond merely not losing money.`}>
              <Table dense head={["Payoff", "Break-even", `Needed for ${target} %`, "Margin"]} rows={v.required_win_rate.map((r, i) => {
                const be = v.breakeven_win_rate[i].win_rate;
                return [r.payoff.toFixed(2), pct(be, 1), r.win_rate === null ? "off the map" : `${r.at_grid_edge ? "≤ " : ""}${pct(r.win_rate, 1)}`, r.win_rate === null ? "—" : pts(r.win_rate - be)];
              })} />
              <ul className="mt-3 list-disc space-y-1 pl-4 text-xs text-ink-2">
                <li>Costs per trade: {v.costs_in_trades ? "already inside your trades' R, so the map adds none" : `${v.cost_per_trade_r.toFixed(3)} units (commission on both fills plus swap for the holding time)`}.</li>
                {pos?.cloud_summary?.win_rate_ci95 ? <li>Your win rate could plausibly be {pct(pos.cloud_summary.win_rate_ci95[0], 0)}–{pct(pos.cloud_summary.win_rate_ci95[1], 0)} with the same skill (95 % of resamples); the cloud on the map shows it.</li> : null}
                {pos?.cloud_summary?.mean_p_pass !== undefined && pos?.cloud_summary?.mean_p_pass !== null ? <li>Averaged over that cloud, the chance of passing is {pct(pos.cloud_summary.mean_p_pass, 0)}.</li> : null}
              </ul>
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
