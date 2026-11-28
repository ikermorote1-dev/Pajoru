# Project status

**Version 0.7.2 · 2026-11-28.** Stages A–H of the [roadmap](ROADMAP.md) are complete. This page records what works, how it was verified, and what is still open. Every claim below points to an automated test or to a check that was actually run. Nothing here is a plan written as if it were done.

## The twelve systems

| # | System | State | Verified by |
|---|--------|-------|-------------|
| 01 | Market DNA | Working | `tests/unit/test_dna.py`: estimators recover known σ; GARCH recovers simulated parameters; HMM recovers state sequences; detectors scored against synthetic ground truth. Reviewed on real Binance data in the UI |
| 02 | Market Twin | Working | `tests/unit/test_twin_butterfly.py`: MST spans the assets; exact MDS on Euclidean input; SMACOF never raises stress; Procrustes reduces frame jumps. 3-D view reviewed on real data |
| 03 | Financial Time Machine | Working | Hypothesis property test: no bar after the cursor. Saved and stateless frames are identical. WebSocket play/pause/seek/speed. Period comparison |
| 04 | Butterfly Engine | Working | GBM matches analytical moments; bootstrap keeps the first two moments; the same seed gives the same hash; sensitivity uses common random numbers |
| 05 | AI Market Investigator | Working (offline provider); Anthropic provider not exercised live | Verifier rejects fabricated numbers, dates, assets, forward-looking and causal language. Permission violations raise. Fallback chain and cost accounting tested with a mocked SDK client. End-to-end run in Playwright |
| 06 | Risk Intelligence + Pass Map + Trader Card + Risk Copilot | Working; live MyFundedPerps account and trading history via the official API (read-only) | Gambler's-ruin closed form; Risk Copilot (`tests/unit/test_breach.py`): matches the reflection-principle answer, calibrated out of sample (Brier skill 0.40, ECE 0.012, AUC 0.89, slope 0.99 on 2,000 situations); Trader Card (`tests/unit/test_trader_card.py`, `tests/api/test_api_cards.py`): figures equal the fills, verdicts need an interval that excludes zero, publish/read/delete permissions; Pass Map (`tests/unit/test_pass_map.py`): a one-square map equals the simulator exactly and the map is monotone under common random numbers; hand-computed rule fixtures (static, trailing intraday and end-of-day, daily loss with time-zone reset, consistency); Hyperliquid parsers on recorded real responses |
| 07 | Event Intelligence | Working; seed events end 2025-12-10 | Every seed event has a source and times. The event study detects an injected shock and the placebo stays at the nominal rate. Point-in-time visibility |
| 08 | Quant Laboratory + Bot Lab | Working | Next-bar execution (perfect-foresight signal yields nothing impossible); every signal is truncation-invariant (property test); walk-forward never sees test data; PSR calibrated under the null; DSR deflates the best of 50 noise strategies; PBO ≈ 0.5 on noise. Bot Lab (`tests/unit/test_botlab.py`): signals never use future bars (property test); stop first when a bar touches both levels; gaps fill at the open; exact costs; the choice of parameters is unchanged when test-period data is rewritten; noise yields no edge verdict |
| 09 | Market Memory | Working | The exact title ranks first; the LSA component finds related documents; hypothesis versions are immutable |
| 10 | Global API & SDK | Working | OpenAPI contract snapshot (119 operations, breaking changes fail CI); scopes; 429 with `Retry-After`; Python SDK and WebSocket against a live server; TypeScript SDK tests |
| 11 | Control Center | Working | Status reports a stopped Redis, a stopped database, and live vs stale worker heartbeats (`tests/integration/test_control_status.py`); audit and usage recorded; errors grouped |
| 12 | Research Network | Working | Publish → verify → `reproduced`; changed data → `data_drift`; the score ignores returns (test) |

## Where each check ran

| Check | This container | CI (GitHub Actions) |
|-------|----------------|---------------------|
| Backend + Python SDK tests (SQLite + PostgreSQL + Redis) | ✔ 356 passed (PostgreSQL 16, Redis 7) | ✔ 267 passed on **TimescaleDB** + Redis at `4b90fb5`; line coverage 86 % |
| Concurrent migrations (3 processes, empty DB) | ✔ PostgreSQL, 5 repeated runs | ✔ TimescaleDB |
| ruff, ruff format, mypy --strict (134 files) | ✔ | ✔ |
| Frontend: ESLint, `tsc`, Vitest, `next build` | ✔ 15 unit tests | ✔ |
| TypeScript SDK | ✔ 4 tests | ✔ |
| Playwright end-to-end | ✔ 28/28 against the **real-data** demo | ✔ 18/18 against the synthetic demo |
| `pip-audit` / `npm audit --omit=dev --audit-level=high` | — | ✔ no known vulnerabilities / ✔ |
| Docker images build; `docker compose config` | — (no Docker daemon) | ✔ |
| Full production stack (`docker-compose.prod.yml`: Caddy HTTPS, TimescaleDB, Redis, API, worker, web) | — (no Docker daemon) | ✔ starts, seeds the demo, accepts an HTTPS login; status reports TimescaleDB and live workers |
| Anthropic API live call | **not run** (no key; request shape and failures tested with a mocked client) | not run |
| Market Twin at 200 nodes, ≥ 50 fps on a laptop (ROADMAP D-1) | **not measured** | not measured |
| Accessibility: axe-core WCAG 2.1 A/AA | ✔ 0 violations (14 pages + 11 result states; Pass Map and Bot Lab results re-scanned for 0.4.0) | — |

The CI column refers to commit `4b90fb5`; later commits added tests (rate-limit costs, MyFundedPerps API). The Actions tab shows the result for every commit. The CI status of each commit is on the repository's Actions tab. The first CI run caught one defect that only TimescaleDB could show: default hypertable indexes made the schema drift from the models. It was fixed by creating hypertables without those indexes.

## Real data in the demo

`nexus demo --real` downloads Binance USD-M monthly archives. Each archive is checked against its published SHA-256 before parsing. The demo used for the UI review holds 8 perpetuals (BTC, ETH, SOL, BNB, XRP, DOGE, LINK, AVAX): hourly bars from 2023-01-01 to 2026-10-31 (33,600 bars each), 368 of 368 archives verified, plus funding rates. The last month is always the last *complete* month, because Binance publishes monthly archives after the month ends. Real and synthetic series are never mixed in one analysis (the API refuses it).

## Open items

1. **Limits of the trading-history analysis.** Pajoru rebuilds trades from the fills (GET only). It was tested on a real sandbox account, where the balance reconciled to the cent, and on synthetic fills (adding to positions, partial closes, flips, pagination). Two gaps remain:
   - The API does not attribute swap per trade, so Pajoru reconciles total swap from the balance.
   - Historical open P&L is not available, so floor touches between closing fills can be missed.

   The simulator charges swap for the holding time entered.
2. **Plan profiles follow the official documentation as of 2026-11-28.** Earlier third-party figures were wrong on the commission (0.03% per fill, not 0.005%) and on the daily reset (midnight New York, not 00:00 UTC). The old profile IDs still resolve to the official profiles.
3. **Event coverage ends 2025-12-10** (49 curated events, 2016-07-09 → 2025-12-10). Replays and event studies after that date show no documented events. New events must be added with a source; Pajoru never generates real-world events.
4. **Anthropic provider not exercised live.** Model `claude-opus-5-5`, structured JSON output, server-side model fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`), budget guard. Only mocked-client tests ran.
5. **Deployment verified in CI, not yet on a public server.** CI starts the production stack behind HTTPS with every push. It has not yet run on a real server with a real domain and certificate.
6. **Volume-spike default (6 robust σ) is strict on real hourly data.** Intraday seasonality widens the MAD, and on BTC 2023–2026 no hour passes (the maximum is 4.9). This is documented on the method card. Seasonal adjustment is future work.
7. **Rate limits are per process without Redis.** Compose provides Redis, so its limits are shared by all API processes.
8. **Accessibility.** An automated axe-core 4.10.3 scan (WCAG 2.1 A/AA, contrast included) of all 14 pages, anonymous, and of 11 signed-in result states reports **0 violations**. One issue was found and fixed: scrollable code blocks could not be reached by keyboard. No manual screen-reader audit has been done.

## Changes made during the end-to-end review

Running every page against the real-data demo found and fixed these defects. Each fix has a test:

- Candle charts used LTTB point selection, which dropped true highs and lows. They now aggregate OHLCV (high = max, low = min) and state the resolution.
- Classical MDS collapsed nearly equicorrelated assets onto one point. A SMACOF refinement now runs on top (stress on the latest real frame: 0.27 → 0.17).
- Anonymous visitors could not replay history. A stateless point-in-time frame endpoint now serves them.
- Private lists returned 401 errors to anonymous visitors. They now show a sign-in prompt.
- CSS upper-casing turned "σ" into "Σ" and "ρ" into "Ρ" in labels.
- The Control Center showed synthetic ingestions as "0/1 SHA-256".
- PostgreSQL migration race between containers starting together.
- Production accepted the documented placeholder secret.
