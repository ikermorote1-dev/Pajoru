# Changelog

All notable changes are recorded here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/). The HTTP API is versioned separately under `/api/v1`, and breaking changes are guarded by the OpenAPI contract test.

## [0.7.2] — 2026-11-28

### Fixed
Found in a full correctness review of 0.1–0.3. Each fix has a regression test in `tests/unit/test_review_fixes.py` or `tests/api/test_api_mfp_keys.py`:
- **Database commits.** Writes are committed before the response is sent (`Depends(get_session, scope="function")`, FastAPI ≥ 0.121). A 2xx can no longer hide a failed commit, and a job id returned by a 202 is readable at once.
- **Rule evaluation.**
  - A breach after the profit target no longer turns a passed evaluation into a failed one.
  - The pass waits for the minimum number of trading days.
- **Bot Lab evaluation runs.**
  - Trades still open after the last entry are settled.
  - A run that was only briefly out of room is no longer reported as stalled.
  - Grids are size-checked before they are built.
  - Parameters that cannot work (period 0, fast 0) are refused instead of crashing.
- **MyFundedPerps client.** Cursors, account ids and order queries are URL-encoded, and a null balance falls back to the starting balance.
- **LLM budget.** Calls that fail after being billed now count against the monthly budget. A model missing from the price list is priced as the configured model.
- **Control Center.**
  - The usage view flushes the real telemetry recorder.
  - An admin cannot deactivate their own account.
- **Rule profiles.** Built-in profiles are written once at start-up, and lookups are read-only. Concurrent first requests no longer race on inserts.
- **Sandbox bot.**
  - Accounts without a daily loss limit keep a drawdown reserve and can be flattened.
  - After five consecutive failures the bot pauses until the next New York day.
  - A market with a bad quote is skipped instead of stopping the market list.
  - Several entries in one scan account for the margin already used.
- **Bot backtest.** It settles trades still open at the end. Its description now states that the live bot's emergency close-all is not modelled.

## [0.7.1] — 2026-11-28

### Fixed
Found in a full correctness review of 0.4–0.7:
- **Daylight saving.** Minutes to the New York reset were off by an hour on the two days a year the clocks change, in the copilot and in the calibration study. They now use timestamp arithmetic, with a regression test for 2026-03-08 and 2026-11-01.
- **Server key.** The server's MyFundedPerps key (`NEXUS_MFP_API_KEY`) is used only for administrators, in every MyFundedPerps endpoint. Publishing a Trader Card always needs the caller's own key.
- **Account-number mask.** It no longer shows a short account number in full.
- **Loss at the stop.** It now uses the same fill price as the simulation; before, slippage on the stop distance understated it.
- **Copilot sessions.**
  - They are built outside the global lock, so one slow request no longer blocks other users.
  - An explicit `account_id` must belong to the key.
  - Idle sessions are evicted by a background thread, which closes their stream and HTTP clients.
  - The account is re-read whenever the stream reports a change, so equity is never mixed from two moments.
- **Positions without a public price feed** no longer break the copilot:
  - with a stop, the stop is assumed to fill (conservative);
  - without one, the probability is shown as a lower bound (≥).
- **Trader Card.** It shows no chance of passing when the trader's average loss is outside the risk range the simulation covers, instead of simulating another risk.
- **Bot Lab hand-off.** Trades per day are capped at 100, so busy bots can be sent to the Pass Map.
- **Calibration study.** It downloads again when the cached minutes do not cover the requested range. The report is regenerated with the corrected stop-loss formula.
- **Copilot and Mission Control pages.** They no longer show the previous account's data after switching keys, and the risk tape resets.
- **Sandbox bot.**
  - `--until-closed-trades` and `--deadline-hours` also work on a day the bot halted itself.
  - Only HTTPS URLs are opened.
  - Lint is clean.
- **Dependencies.** `websockets` is declared as a dependency.

## [0.7.0] — 2026-11-28

### Added
- **Mission Control** (`/mission`): every live number of the Risk Copilot on one terminal-style screen, with a full-screen mode.
  - **Header and tickers:** a header with counters and a UTC clock, and live tickers.
  - **Charts:** the breach gauge with a session risk tape, and the equity paths until the reset.
  - **Risk orb:** positions, correlation chords, and a radial histogram of end-of-day equity.
  - **Positions:** stop versus target probabilities per position.
  - **Step log:** each step of a refresh with its timing.
  - **Calibration and stream:** the calibration diagram and scoreboard, and the account stream's events.
- **Copilot payload:** `trace` (steps and timings), `correlation` (positions' 1-minute correlation matrix), and `breach.end_histogram` (where the simulated paths end).

### Fixed
- A stop that the price has already crossed is no longer reported as "no stop". The copilot marks it as crossed and treats the position as closed at the current price, less slippage and commission.

## [0.6.0] — 2026-11-28

### Added
- **Risk Copilot** (`/copilot`, `POST /api/v1/risk/mfp/copilot`): the live probability that a MyFundedPerps account touches its loss floor before the daily reset.
  - Model: filtered historical simulation on 1-minute returns, with EWMA volatility and a stationary block bootstrap of joint standardised returns.
  - Stops, targets and the floor are checked every minute, with a Brownian-bridge correction for touches inside the minute.
  - Contribution of each position to the breach risk, with common random numbers.
  - Equity paths until the reset, alerts (sound and desktop) and refresh every 5 s.
- **Test an order before placing it** (`POST /api/v1/risk/mfp/copilot/what-if`): the breach risk with the order, and the largest size under a chosen risk target.
- **Account stream client** for the MyFundedPerps WebSocket:
  - Bearer header, snapshot then events, and resume with `resume`/`last_seq`/`since`;
  - the 45 s silence rule, and backoff;
  - no retries after 401/403/4001.

  When the stream is unavailable, positions are re-read every 20 s.
- **Calibration study** (`nexus calibrate-breach`, `GET /api/v1/risk/copilot/calibration`): 2,000 out-of-sample situations on 18 months of 1-minute Binance data, with Brier score, skill, ECE, AUC, calibration slope and intercept, a reliability table with Wilson intervals, and three baselines. The report ships with the package.

### Changed
- The rate-limit cost of the polled copilot endpoint is 3 tokens; the what-if endpoint costs 10.

## [0.5.0] — 2026-11-28

### Added
- **Trader Card** (`/card`, `POST /api/v1/risk/mfp/card`): a shareable 1200 × 630 card of a MyFundedPerps account, computed from its fills through the official API (read-only). It shows:
  - the simulated chance of passing under the account's own rules;
  - the edge verdict, from a bootstrap 95 % interval of the result per trade;
  - how close the equity came to each loss floor, and a mini Pass Map with the account's position;
  - a SHA-256 fingerprint of the fills.

  Sandbox cards are labelled on their face, and account numbers are masked by default.
- **Published cards** (`POST /api/v1/risk/mfp/card/publish`, `GET|DELETE /api/v1/cards/{id}`, `GET /api/v1/cards`):
  - the server computes the card itself and stores only the card;
  - the public link works without an account;
  - each published card gets a server-drawn preview image for social links (`/card/<id>/opengraph-image`);
  - the owner can delete the card.
- **PNG export and clipboard copy** of the card in the browser.
- **Sandbox bot:** `--until-closed-trades N` stops opening new positions once the account's closed plus open trades reach N, and exits when N are closed. `--deadline-hours` closes the bot's positions and exits after a time limit.

### Changed
- MyFundedPerps account loading is shared by the trading history, the Pass Map and the Trader Card.
- Database migration `0002` adds the `trader_cards` table.

## [0.4.0] — 2026-11-28

### Added
- **Pass Map** (`/pass-map`, `POST /api/v1/risk/pass-map`): a heatmap of the chance of passing an evaluation over win rate × payoff.
  - Every square runs the Prop Challenge Simulator's day-by-day engine with common random numbers; layers for pass, daily-loss fail, drawdown fail, unresolved and median days to pass.
  - Overlays: the break-even line after costs and the line where the odds reach a chosen target, with a table of the win rate each payoff needs.
  - Your position from a manual point, a MyFundedPerps account (its own rules and trades), a Bot Lab bot or pasted R-multiples, with a 400-resample bootstrap cloud and the same simulation run on your own R-multiples.
- **Bot Lab:** "Put this bot on the Pass Map" sends the test-period trades, their frequency and holding time.

### Changed
- The simulator's daily loop is shared by the Prop Challenge Simulator and the Pass Map; results for the same seed are unchanged.

## [0.3.0] — 2026-11-28

### Added
- **Bot Lab** (`/bot-lab`, `POST /api/v1/botlab/backtest`): EMA crossover, Donchian breakout and RSI reversion bots.
  - Execution: ATR stop and target; next-bar execution; stop first when a bar touches both levels; gap fills; commission and hourly swap.
  - Selection: the grid is chosen on the training period and judged on the later test period, with a Deflated Sharpe for the number of combinations.
  - Evaluation: monthly evaluation runs under your rules and daily-loss reserve.
- **Trading history from the MyFundedPerps API** (`POST /api/v1/risk/mfp/history`, Risk → Live account → Analyse my trading history):
  - Trades: rebuilt from fills, with R from attached stops, commissions and reconciled swap.
  - Results: realized equity checked against the account's rules, plus results by market, side, New York hour and weekday.
  - Odds: evaluation odds from your own results once you have 20 trades or more.
- **Simulator:** charges swap for the average holding time.

## [0.2.0] — 2026-11-28

### Added
- **Live MyFundedPerps account (read-only)** through the official REST API: equity, daily-loss room and share used, static-drawdown room, profit still needed, the account's own rules and open positions. Available as `POST /api/v1/risk/mfp/snapshot` and as the Risk Intelligence → Live account tab. Rules can be sent straight to the simulator and the compliance check. The client sends only `GET` requests; the key is never stored or logged.

### Changed
- The product is now called **Pajoru**.
- MyFundedPerps plan profiles now follow the firm's official documentation: 0.03% commission per fill on crypto, daily reset at midnight New York, and Elite with a 3% daily loss limit added. The old `*-reported` IDs still resolve.

## [0.1.0] — 2026-11-27

First public release. Twelve systems, the web app, the API with Python and TypeScript SDKs, Docker images and CI.

### Added

- **Foundation.** Epistemic contract (status + provenance + method cards for 22 methods), UTC epoch-ms time model, canonical data snapshots (SHA-256), reproducibility manifests and result hashes. Database-backed job queue (`SKIP LOCKED` on PostgreSQL) with heartbeats, retries and stale-job recovery. Structured logging with redaction, Prometheus metrics, grouped error tracking.
- **Data layer.** Binance USD-M archive provider (SHA-256-verified monthly files), Hyperliquid `info` provider, CSV import, synthetic generator with ground truth, quality scoring, idempotent ingestion, point-in-time view, optional TimescaleDB hypertables.
- **01 Market DNA.** Volatility estimators, EWMA, GARCH(1,1), Gaussian HMM regimes, shocks, volume spikes and variance breaks, correlation (Fisher CI, Ledoit–Wolf, rolling, lead–lag), seasonality, fingerprint, analog search.
- **02 Market Twin.** Correlation network (MST, clusters, MDS refined by SMACOF, Procrustes-aligned timeline, absorption ratio) and a Three.js 3-D view.
- **03 Financial Time Machine.** Point-in-time replay (saved sessions with data hashes and notes, or stateless frames), knowable-events feed, WebSocket playback, period comparison.
- **04 Butterfly Engine.** GBM, stationary bootstrap, GARCH-FHS and jump models; perturbations; sensitivity with common random numbers; saved reproducible simulations.
- **05 AI Market Investigator.** Eight agents with a tool permission table, an evidence ledger, a claim verifier, a grounding score, an offline provider, the Anthropic provider (structured output, server-side fallback, budget guard) and per-call token and cost accounting.
- **06 Risk Intelligence.** Prop-firm rule engine, MyFundedPerps profiles (from third-party sources in 0.1.0; official since 0.2.0), Prop Challenge Simulator, VaR/ES, drawdowns, position sizing, read-only accounts (Hyperliquid by address, CSV statements).
- **07 Event Intelligence.** 49 curated events with sources and `known_at`, event studies with a placebo test, detected shocks stored with an unknown cause.
- **08 Quant Laboratory.** Signal catalogue with a leakage audit, backtester with costs and funding, walk-forward and holdout, PSR, DSR, PBO, bootstrap CIs, Benjamini–Hochberg, experiment versioning and re-runs, notebook.
- **09 Market Memory.** Auto-indexing, hybrid BM25 + LSA search, notes and bookmarks, versioned hypotheses.
- **10 Global API & SDK.** 106 REST operations, WebSocket replay, sessions with CSRF, scoped API keys, Redis-backed rate limits, usage analytics, Python and TypeScript SDKs.
- **11 Control Center.** Status (database, Redis, workers, jobs, cache), data freshness and checksums, model health, jobs, audit log, errors, usage, users.
- **12 Research Network.** Publications, independent verification (`reproduced` / `data_drift` / `failed`), reviews, forks, and a quality leaderboard that ignores returns.
- **Web app.** Next.js 16 with a dark navy design system, loading, empty and error states, a methodology drawer on every result, and sign-in or account creation.
- **Operations.** Non-root Docker images, Docker Compose (TimescaleDB, Redis, API, worker, web, seed), and a GitHub Actions pipeline (lint, types, tests on TimescaleDB + Redis, audits, Playwright, Docker builds).

### Fixed during the release review

- Candle charts now aggregate OHLCV instead of selecting points (true highs and lows are kept).
- The Market Twin layout no longer collapses equicorrelated assets.
- TimescaleDB schema drift: default hypertable indexes are no longer created.
- Concurrent migrations from several containers are serialised with an advisory lock.
- Production refuses the documented placeholder secret.
- Compute-heavy anonymous POSTs (simulator, network timeline, event study) cost 10 rate-limit tokens.
