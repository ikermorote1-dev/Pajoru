# Testing

A look-ahead bug or a mis-scaled estimator still returns a believable number, so most tests check known answers and mathematical properties rather than "the endpoint returns 200". Every random test uses a fixed seed, and tolerances come from the sampling error of what is being tested.

## Suites

| Area | Where | What it checks |
|---|---|---|
| Analytics | `backend/tests/unit/` | Estimators recover the parameters of simulated processes (σ, GARCH, HMM states, Hill, Hurst). Detectors are scored against the synthetic generator's ground truth. Closed forms: GBM moments, gambler's ruin, PSR. PSR, DSR, PBO and placebo event dates behave as expected on noise. |
| No look-ahead | `test_core.py`, `test_quant.py` | Every signal gives the same values when the future is cut off (Hypothesis). Walk-forward never sees test data. Replay never returns a bar after the cursor. |
| Investigator | `test_verifier.py` | The claim checker rejects made-up numbers, dates, assets, forecasts and causal wording. |
| Data providers | `test_providers.py` | Binance archive and Hyperliquid parsers on recorded real responses; a wrong checksum is rejected. |
| Bot tester | `test_botlab.py`, `test_api_botlab.py` | Next-bar entry, stop first when a bar touches both levels, gap fills, exact commission and swap, parameter choice unaffected by test-period data, no edge found on noise. |
| Pass map | `test_pass_map.py`, `test_api_pass_map.py` | A one-square map equals the evaluation simulator exactly; odds never fall as win rate or payoff rise; layers add up to 1; lines and the bootstrap position. |
| Breach risk | `test_breach.py`, `test_mfp_stream.py`, `test_copilot.py`, `test_api_copilot.py` | Matches the reflection-principle probability only with the in-minute correction; a stop above the floor removes the breach; a perfect hedge can't breach; reruns are identical; the size solver stays under its target. The stream client sends the key in a header, resumes correctly and stops on 401. GET requests only. |
| Pre-trade gate | `test_gate.py`, `test_api_mfp_connect.py`, `test_mcp_server.py`, `test_mfp_bot_guide.py` | GO when every check passes; each hard failure blocks; the breach limit resizes to the largest safe size and the policy to its risk, the tighter one winning; a losing edge never sizes from the policy's bold bet; limits-only mode; the demo account is blocked on its edge; the MCP server's four tools through an in-memory MCP client; the bot skips on BLOCK, sends the smaller size on RESIZE and fails closed. |
| Discipline checks | `test_discipline.py` | Streaks follow the order of closing; quick re-entries after a loss are found and compared; sizing up after losses shows in the ratio; groups under 5 trades are not judged. |
| Trade replay | `test_replay.py`, `test_api_mfp_connect.py` | Decisions never change when later trades change (no look-ahead); the policy path is the same trades resized; it stops once the trades so far lose after costs; breaches and passes are found at the trade that crossed, including a target reached exactly; trades without R are refused. |
| Risk policy | `test_sizing.py`, `test_api_policy.py` | A fixed risk matches the evaluation simulator; the policy's value is confirmed by simulation with exact rules; a fair game reaches the optional-stopping bound 0.055/0.105; a losing game prefers bold play; fewer than 20 own trades are topped up with the assumed edge, one trade at a time, with no jump at 20; risk shrinks near the daily floor; today's state is read from a MyFundedPerps account with GET only. |
| MyFundedPerps API guide | `test_mfp_guide.py`, `test_api_mfp_connect.py`, `test_mfp_stream.py`, `test_mfp_bot_guide.py` | Per-key GET pacing, public catalogue without the key, Retry-After with jitter, error codes and request ids, rate-limit warnings, rules from the trading policy, fill paging within budget, shared account reads, server-held keys behind tokens, stream close codes, replay de-duplication, one socket per key, and the bot's idempotent retries, reconciliation by client order id and bulk resumes. |
| Trader card | `test_trader_card.py`, `test_api_cards.py`, `frontend/src/lib/card.test.ts` | Figures equal the fills; the edge is only called when its interval excludes zero; the fingerprint ignores fill order; account numbers masked; publish, read and delete permissions. |
| Trading history | `test_mfp_history.py` | Fills grouped into trades (adding, partial close, flip, rejected fills), pagination, balance reconciliation. |
| Review fixes | `test_review_fixes.py`, `test_api_mfp_keys.py` | One test per defect found in the two correctness reviews. |
| Integration | `backend/tests/integration/` | Idempotent ingestion, job queue under concurrency, migrations up and down, three processes migrating at once, status page with Redis, database or workers stopped. |
| API | `backend/tests/api/` | Sessions, CSRF, API-key scopes, rate limits with `Retry-After`, error envelope, every endpoint. |
| Contract | `backend/tests/contract/` | Removing an operation or adding a required input fails. |
| SDKs | `sdk/python/tests/`, `sdk/typescript/test/` | Python client and WebSocket replay against a live server; TypeScript client with a mocked `fetch`. |
| Frontend | `frontend/src/**/*.test.ts(x)`, `frontend/e2e/` | Formatting, CSRF and error handling, status labels always have text. Playwright opens every page and runs the main flows. |

Tests that need PostgreSQL or Redis are skipped unless `NEXUS_TEST_POSTGRES_URL` and `NEXUS_TEST_REDIS_URL` are set. CI sets both, with TimescaleDB as the PostgreSQL server.

The breach-risk calibration study (`nexus calibrate-breach`) is not part of CI. It takes about 15 minutes on 4 cores; its output is `backend/src/nexus/risk/data/breach_calibration.json`.

## Running them

```bash
# backend + Python SDK
cd backend && python3.13 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]" -e ../sdk/python "websockets>=12"
ruff check src tests && ruff format --check src tests && mypy
pytest tests ../sdk/python/tests

# TypeScript SDK
cd sdk/typescript && npm ci && npm test

# frontend
cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build

# end to end
export NEXUS_PUBLIC_READ=true NEXUS_DEMO_PASSWORD=e2e-researcher-pass NEXUS_RATE_LIMIT_CAPACITY=5000 NEXUS_RATE_LIMIT_REFILL_PER_S=100
(cd backend && nexus demo && nexus serve --port 8000 &)
(cd frontend && npm run build && npm start &)
cd frontend && E2E_PASSWORD=e2e-researcher-pass npx playwright test --trace off
```

## Last results

| Check | Result |
|---|---|
| Backend tests | 0.18.0: 417 passed, 17 skipped (no PostgreSQL or Redis in this run). 0.7.2: 356 passed with PostgreSQL 16 and Redis 7. CI runs them on TimescaleDB with Redis |
| ruff, ruff format, mypy --strict | clean |
| Frontend lint, types, unit tests, build | clean, 15 unit tests |
| Playwright | 32 of 32 (0.18.0) |
| `pip-audit`, `npm audit` | no known vulnerabilities (CI) |
| Free hosting limits (0.1 CPU, 512 MB, both servers confined with cgroups) | demo flow passes: Desk readings 1.4 s after the click, next-trade risk 10 s, risk policy solve 10 s, 30 s of live refresh without errors, peak memory 212 MB. The image itself was not built here (no outbound network from containers) |
| Docker images and the production stack (Caddy HTTPS, TimescaleDB, Redis, API, worker, web) | built and started in CI, including an HTTPS login |
| Accessibility (axe-core 4.10.3, WCAG 2.1 A/AA, contrast included) | 0 violations on 21 pages (0.17.0), signed out |

The Actions tab has the result for every commit.

## Known limits

- **Trading history.** The API doesn't attribute swap to individual trades, so total swap is reconciled from the balance. Open P&L between fills isn't available, so a floor touch between two closing fills can be missed.
- **Plan profiles** follow the official documentation as of 2026-11-28. Rules read from an account take precedence.
- **Events end on 2025-12-10** (49 events, each with a source). Later replays show none. Pajoru never generates events.
- **Volume spikes.** The default threshold (6 robust σ) is strict on real hourly data; on BTC 2023–2026 no hour passes it.
- **Rate limits** are per process without Redis. Docker Compose includes Redis.

## Not tested

- A live call to the Anthropic API. Only a mocked client ran.
- A deployment on a real server and domain. CI starts the same stack with a local certificate.
- Frame rate of the 3-D correlation view at 200 nodes.
- A manual screen-reader pass, and an accessibility scan of signed-in result states with the 0.15.0 colours.
