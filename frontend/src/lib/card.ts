/** Trader Card data (from POST /risk/mfp/card or GET /cards/{id}) and helpers shared by the card views. */

export interface CardMap {
  win_rates: number[]; payoffs: number[]; p_pass: number[][]; target_p_pass: number;
  required_win_rate: Array<{ payoff: number; win_rate: number | null }>;
  breakeven_win_rate: Array<{ payoff: number; win_rate: number }>;
  point: { win_rate: number; payoff: number }; cloud: Array<[number, number]>;
}

export interface Card {
  kind: "pajoru.trader_card"; version: number; environment: "sandbox" | "live"; environment_note: string;
  account: { number: string | null; stage: string | null; status: string | null; starting_balance: number };
  rules: { profit_target_pct: number | null; daily_loss_pct: number | null; max_drawdown_pct: number; drawdown_type: string };
  period: { first_trade: number | null; last_trade: number | null; trading_days: number };
  trades: { count: number; win_rate: number | null; payoff: number | null; net_pnl: number; return_pct: number | null; commissions: number; other_charges: number; mean_r: number | null };
  edge: { code: "positive" | "negative" | "undetermined" | "too_few" | "no_trades"; text: string; mean: number | null; ci95: [number, number] | null };
  rules_distance: { compliance: string | null; breaches: number; closest_to_daily_floor: number | null; closest_to_drawdown_floor: number | null; daily_allowance: number | null; drawdown_allowance: number };
  best_market: { name: string; net: number; trades: number } | null; worst_market: { name: string; net: number; trades: number } | null;
  best_hour: { name: string; net: number; trades: number } | null; worst_hour: { name: string; net: number; trades: number } | null;
  odds: { status: "simulated"; p_pass: number; ci95: [number, number]; basis: "own_trades" | "two_outcome"; median_days_to_pass: number | null; p_fail_daily: number; p_fail_drawdown: number; risk_per_trade: number; trades_per_day: number; max_days: number; needed_win_rate: number | null; share_in_passing_zone: number | null } | null;
  odds_needs: string | null;
  map: CardMap | null;
  fingerprint: { sha256: string; fills: number; note: string };
  computed_at: number; engine_version: string; source: string; disclaimer: string;
}

export interface PublishedCard { id: string; created_at: number; environment: string; card: Card }

/** Sequential ramp of the app (dark navy → light blue), as a plain function usable on the server too. */
export function ramp(t: number): string {
  const a = [0x10, 0x29, 0x4d], b = [0x9d, 0xc8, 0xf7];
  const x = Math.min(1, Math.max(0, t));
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * x)).join(",")})`;
}

export const EDGE_TONE: Record<Card["edge"]["code"], string> = {
  positive: "#3ecf8e", negative: "#eb6263", undetermined: "#e5b13a", too_few: "#8ea0b8", no_trades: "#8ea0b8",
};

export const EDGE_LABEL: Record<Card["edge"]["code"], string> = {
  positive: "Edge: positive", negative: "Edge: negative", undetermined: "Edge: not yet proven", too_few: "Edge: too early to tell", no_trades: "No trades yet",
};

export const money = (v: number | null | undefined, signed = false) => {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  const s = a >= 10 ? Math.round(a).toLocaleString("en-US") : a.toFixed(2).replace(/\.00$/, "");
  return `${v < 0 ? "−" : signed && v > 0 ? "+" : ""}$${s}`;
};

export const pctText = (v: number | null | undefined, d = 0) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(d)} %`);

export const day = (ms: number | null) => (ms === null ? "—" : new Date(ms).toISOString().slice(0, 10));

export function shareText(card: Card): string {
  const env = card.environment === "sandbox" ? " (sandbox)" : "";
  if (card.odds) return `My Pajoru Trader Card${env}: ${pctText(card.odds.p_pass)} simulated chance of passing my MyFundedPerps evaluation, from my own ${card.trades.count} trades.`;
  return `My Pajoru Trader Card${env}: ${card.trades.count} trades read from the MyFundedPerps API.`;
}
