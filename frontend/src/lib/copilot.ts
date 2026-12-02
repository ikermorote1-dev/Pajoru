/** Shapes returned by POST /risk/mfp/copilot (Risk Copilot) and GET /risk/copilot/calibration. */

export interface CopilotRow {
  market_id: string; symbol: string; feed: string | null; side: "long" | "short"; size: number; entry: number; price: number; unrealized: number;
  stop: number | null; stop_status?: "working" | "crossed" | "none" | "unpriced"; take: number | null; loss_at_stop: number | null; p_stop?: number | null; p_take?: number | null; contribution?: number | null;
}

export interface CopilotEvent { type: string; event: string | null; time: number | null; symbol: string | null; side: string | null; size: number | null; price: number | null; reason: string | null }

export interface CopilotView {
  environment: "sandbox" | "live";
  account: {
    number: string; equity: number; equity_snapshot: number; equity_status: "observed" | "estimated"; equity_snapshot_age_s: number;
    daily_floor: number | null; drawdown_floor: number | null; floor: number; binding: "daily_loss" | "drawdown"; room: number; minutes_to_reset: number; reset_at: number;
  };
  breach: {
    p: number; complete?: boolean; se: number; median_minutes_to_breach: number | null; end_equity: { q05: number; median: number; q95: number } | null;
    fan: number[][]; n_paths: number; end_histogram: { edges: number[]; counts: number[] } | null;
  };
  stops: { unprotected: string[]; equity_if_all_stops_fill: number | null; stops_keep_you_above_floor: boolean | null };
  positions: CopilotRow[];
  stream: { state: string; reason: string | null; events: CopilotEvent[]; last_seq?: number | null };
  /** X-RateLimit-Warning MyFundedPerps sent for this key in the last 10 minutes */
  rate_warning?: { warning: string; seconds_ago: number } | null;
  data: { prices: string; history_minutes: number | null; minute_volatility: Record<string, number> };
  correlation: { markets: string[]; matrix: number[][] } | null;
  /** MyFundedPerps markets the account can trade */
  markets?: Array<{ market_id: string; symbol: string | null }>;
  trace: Array<{ step: string; ms: number; at_ms: number; detail: string }>;
  notes: string[];
  computed_at: number;
}

export interface CalibrationReport {
  situations: number; breaches: number; seed: number;
  model: Record<string, number | boolean>;
  data: { symbols: string[]; first_minute: number; last_minute: number; archives: number; all_checksums_verified: boolean; archives_fingerprint: string };
  scores: Record<string, {
    brier: number; brier_skill: number | null; ece: number; auc: number | null; calibration_slope: number; calibration_intercept: number; log_loss: number;
    reliability: Array<{ bin: [number, number]; n: number; mean_forecast: number; observed: number; observed_ci95: [number, number] }>;
  }>;
}
