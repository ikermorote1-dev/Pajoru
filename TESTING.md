# Testing

Quantitative software fails silently: a look-ahead bug or a mis-scaled estimator still returns a plausible number. The tests therefore check **mathematical properties and known answers**, not just that endpoints respond. Where each suite ran and with what result is recorded in [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Suites

| Suite | Location | What it establishes |
|-------|----------|---------------------|
| Unit: analytics | `backend/tests/unit/` | Estimators recover parameters of simulated processes (σ, GARCH α/β, HMM states, Hill index, Hurst); detectors are scored against the synthetic generator's ground truth; closed forms (GBM moments, gambler's ruin, PSR normal case); calibration under the null (PSR, DSR, PBO ≈ 0.5, placebo event dates) |
| Unit: integrity | `backend/tests/unit/test_core.py`, `test_quant.py`, `test_verifier.py` | Snapshot hashes change with any value and ignore row/column order; truncation invariance of every signal (Hypothesis); walk-forward isolation; the claim verifier rejects fabricated numbers, dates, assets, forward-looking and causal language |
| Unit: providers | `backend/tests/unit/test_providers.py` | Parsers for Binance archives (headered and headerless, µs timestamps, checksum mismatch rejected) and Hyperliquid responses, using **recorded real responses** in `backend/tests/fixtures/` |
| Integration | `backend/tests/integration/` | Idempotent ingestion; point-in-time view; job queue (no double claim under concurrency, retries, stale recovery); migrations up/down and models = migrations; concurrent migrations from three processes; Control Center status with Redis, database and workers stopped |
| API | `backend/tests/api/` | Auth (sessions, CSRF, API-key scopes ≤ role), rate limiting (429 + `Retry-After`), error envelope, every system's endpoints with synthetic data |
| Contract | `backend/tests/contract/` | OpenAPI snapshot: removing an operation or adding a required input fails |
| Python SDK | `sdk/python/tests/` | REST workflow and WebSocket replay against a live uvicorn server |
| TypeScript SDK | `sdk/typescript/test/` | Client behaviour with a mocked `fetch` |
| Frontend unit | `frontend/src/**/*.test.ts(x)` | Formatting, CSRF header and error-envelope handling, status badges always carry a text label |
| Bot Lab | `backend/tests/unit/test_botlab.py`, `tests/api/test_api_botlab.py` | No look-ahead in signals (property test), next-bar entry, stop-first rule, gaps, exact commission and swap, the choice of parameters is unaffected by test-period data, noise is not called an edge, and evaluation outcomes (stalled behind the reserve vs breach vs pass) |
| Pass Map | `backend/tests/unit/test_pass_map.py`, `tests/api/test_api_pass_map.py` | A one-square map equals the Prop Challenge Simulator exactly; with common random numbers the odds never fall as win rate or payoff rise (static drawdown); layers add up to 1; commission and swap per trade; break-even and threshold lines; bootstrap position in units of the average loss; maps still drawn when a history is too short; MyFundedPerps source uses GET only and the account's own rules |
| Risk Copilot | `backend/tests/unit/test_breach.py`, `test_mfp_stream.py`, `test_copilot.py`, `tests/api/test_api_copilot.py` | The breach engine matches the reflection-principle probability only with the in-minute correction; a stop above the floor removes the breach; perfect hedges cannot breach; common random numbers give identical reruns and sensible contributions; the size solver stays under its target; gaps in history are dropped. The stream client sends the key in a header and never in the URL, resumes with `last_seq` and `since`, and stops after a 401 without retrying. The service uses GET only, takes the nearest reduce-only stop and target, refuses a price feed more than 3 % from the quote, and estimates equity between snapshots. The calibration report ships with the package |
| Calibration study | `nexus calibrate-breach` (not part of CI: about 15 minutes on 4 cores) | 2,000 out-of-sample situations; results in `backend/src/nexus/risk/data/breach_calibration.json` and the README |
| Review regressions | `backend/tests/unit/test_review_fixes.py`, `tests/api/test_api_mfp_keys.py` | One test per defect fixed in the 0.1–0.7 correctness reviews: pass not undone by a later breach, minimum trading days, open trades settled, temporary lack of room, grid size and parameter checks, URL-encoded cursors, null balance, billed failed LLM calls, admin-only server key, no server key for publishing, admins cannot deactivate themselves |
| Trader Card | `backend/tests/unit/test_trader_card.py`, `tests/api/test_api_cards.py`, `frontend/src/lib/card.test.ts` | Figures equal the fills (count, win rate, payoff, net, commissions, best/worst market); the edge is called only when its interval excludes zero; no odds under 10 trades; the fingerprint ignores fill order and changes with any value; account numbers masked by default; GET only and the key never echoed; publish needs a researcher; anyone can read a published card by its link; only the owner can delete it; the share text says *sandbox* and never shows odds that were not simulated |
| Trading history | `backend/tests/unit/test_mfp_history.py` | Fills grouped into trades (adding, partial close, flip, rejected fills), R from stops and the documented fallback, pagination, GET-only, balance reconciliation, simulation threshold |
| End-to-end | `frontend/e2e/` | All pages render without page errors; anonymous replay and Monte Carlo; read-only MyFundedPerps connection form; Bot Lab verdict; Pass Map with a position and layer switch; Trader Card page, a missing card link and its preview image; Risk Copilot page with its calibration report; Mission Control page; signed-in prop-challenge simulation and offline investigation |

Tests that need PostgreSQL or Redis are skipped unless `NEXUS_TEST_POSTGRES_URL` / `NEXUS_TEST_REDIS_URL` are set. CI sets both, with **TimescaleDB** as the PostgreSQL server.

## Running the suites

```bash
# backend + Python SDK
cd backend && python3.13 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]" -e ../sdk/python "websockets>=12"
ruff check src tests && ruff format --check src tests && mypy
export NEXUS_TEST_POSTGRES_URL=postgresql://postgres:postgres@localhost:5432/postgres   # optional
export NEXUS_TEST_REDIS_URL=redis://localhost:6379/0                                    # optional
pytest tests ../sdk/python/tests

# TypeScript SDK
cd sdk/typescript && npm ci && npm test

# frontend
cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build

# end-to-end: API with the synthetic demo + production web build
export NEXUS_PUBLIC_READ=true NEXUS_DEMO_PASSWORD=e2e-researcher-pass
(cd backend && nexus demo && nexus serve --port 8000 &)
(cd frontend && npm run build && npm start &)
cd frontend && E2E_PASSWORD=e2e-researcher-pass npx playwright test --trace off
```

## Statistical tests and flakiness

Every stochastic test uses a fixed seed. Tolerances are derived from the sampling error of the quantity being tested, not tuned until green. Example: PBO on pure noise has σ ≈ 0.15 per matrix, so the test averages 12 matrices before comparing with 0.5. Where an acceptance criterion turned out to be wrong, the ROADMAP records the revision and the reason (D-1 MDS stress, C-4 PSR/DSR).

## Manual checks performed for v0.1.0

- **UI review on real data.** API and production web build ran against a demo database of 8 Binance perpetuals (2023-01 → 2026-10, 368/368 archives SHA-256-verified). Every page was screenshotted anonymous and signed in: investigation, prop-challenge simulation, Monte Carlo scenario, saved replay and event study. The defects found and fixed are listed in PROJECT_STATUS.md.
- **Investigator on real data** (offline provider): 17 of 17 claims verified, 45 numbers checked against cited evidence, run time about 6 s.
- **Accessibility scan.** axe-core 4.10.3 with WCAG 2.1 A/AA rules, contrast included, on all 14 pages anonymous and on 11 signed-in result states (investigation, simulation, scenario, replay, event study, memory, quant, control, three DNA tabs). It found one issue (scrollable code blocks not keyboard-focusable), which was fixed; the result is now 0 violations.

## Not tested

- A live call to the Anthropic API (no key in the test environment).
- A deployment on a real server and domain. CI does start the production stack (Caddy HTTPS with a local certificate, TimescaleDB, Redis, API, worker, web), seeds it and logs in over HTTPS.
- Frame rate of the 3-D network at 200 nodes on laptop hardware (ROADMAP D-1).
- Manual screen-reader audit (the automated axe scan is above).
