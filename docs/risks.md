# Project risks

Scale: Likelihood (L) and Impact (I) from 1 (low) to 5 (high). Score = L × I. Reviewed at the end of every stage.

| ID | Risk | L | I | Score | Mitigation | Owner module | Status |
|----|------|---|---|-------|------------|--------------|--------|
| R01 | **Look-ahead bias / data leakage** in replay, signals or walk-forward makes results look better than reality. | 4 | 5 | 20 | `PointInTimeView` is the only data path for Time Machine and Quant Lab; truncation-invariance property test on every registered feature; next-bar execution in the backtester; purged/embargoed CV. | data, quant, timemachine | Mitigated in code + tests |
| R02 | **Backtest overfitting** presented as an edge. | 4 | 5 | 20 | Deflated Sharpe Ratio with trial count, PBO (CSCV), out-of-sample walk-forward by default, cost sensitivity, leaderboard excludes returns. | quant, network | Mitigated in code + tests |
| R03 | **AI hallucination** (invented numbers, events or causes). | 4 | 5 | 20 | Evidence ledger, claim-level citations, numeric/date/entity verifier, forward-looking language filter, causes limited to Event DB, grounding score. Offline deterministic provider is the default. | investigator | Mitigated in code + tests |
| R04 | **Simulated output read as a forecast.** | 3 | 5 | 15 | Epistemic status on every value, `simulated` badge, mandatory disclaimer in reports, no "prediction" endpoints. | core, butterfly, frontend | Mitigated |
| R05 | **Provider unavailability / format change** (Binance archive, Hyperliquid API). | 3 | 4 | 12 | Adapter interface, schema validation on parse, recorded fixtures in tests, checksum verification, retries with backoff, synthetic fallback for demos. | data | Mitigated |
| R06 | **Geo-restrictions or terms of use** for market data. | 3 | 4 | 12 | Only documented public endpoints; raw data is not redistributed in the repository (fetch scripts instead); licence/terms reference stored per series. | data | Mitigated |
| R07 | **Prop-firm rules change or are mis-stated** (MyFundedPerps values come from third-party listings). | 4 | 4 | 16 | Profiles carry `source`, `retrieved_at` and `verified=false`; user must confirm values; rule engine is fully parameterised; UI shows "unverified profile" warning. | risk | Mitigated |
| R08 | **Credential exposure** (API keys, LLM keys, account data). | 2 | 5 | 10 | Read-only integrations only (public address), hashed tokens/API keys, log redaction filter, no secrets in repo, secret scanning in CI. | api, core | Mitigated |
| R09 | **Numerical instability** (GARCH/HMM non-convergence, singular covariance). | 3 | 3 | 9 | Bounded optimisation, multiple restarts, convergence flags surfaced as model health, Ledoit–Wolf shrinkage, explicit failure results instead of NaN. | dna | Mitigated |
| R10 | **Scope explosion** (12 systems) causing shallow implementations. | 5 | 4 | 20 | Vertical slices with acceptance criteria; no module marked complete without tests and real data path; PROJECT_STATUS states gaps honestly. | all | Active |
| R11 | **TimescaleDB unavailable** in some environments. | 3 | 2 | 6 | Migration creates hypertables only when the extension exists; plain Postgres and SQLite are supported paths. | db | Mitigated |
| R12 | **Docker not available** in the development container (verified: no daemon). | 5 | 2 | 10 | Compose and Dockerfiles are validated in CI; local mode runs without Docker. | infra | Accepted |
| R13 | **Frontend performance** with large networks / long series. | 3 | 3 | 9 | Instanced rendering in Three.js, server-side downsampling (LTTB) for charts, pagination. | twin, frontend | Planned |
| R14 | **Job queue starvation or stuck jobs.** | 2 | 3 | 6 | Heartbeats, visibility timeout and requeue, max attempts, Control Center visibility. | jobs | Mitigated |
| R15 | **Dependency vulnerabilities.** | 3 | 3 | 9 | `pip-audit` and `npm audit` in CI, lock files, patched framework versions. | infra | Mitigated |
| R16 | **Abuse of the public API** (scraping, DoS through heavy simulations). | 3 | 3 | 9 | Rate limits per key/IP, per-request caps (paths, horizon, grid size), heavy work only through the job queue. | api, butterfly | Mitigated |
| R17 | **Reproducibility drift** across library versions (numpy RNG, BLAS). | 3 | 3 | 9 | Manifest records package versions; verifier distinguishes data drift, code drift and numerical tolerance; PCG64 generator pinned. | network, quant | Mitigated |
| R18 | **Licence issues** (Lightweight Charts attribution, data redistribution). | 2 | 3 | 6 | Attribution kept on; NOTICE file; no third-party data committed. | frontend, data | Mitigated |

## Assumptions

- A1. Network access to `api.hyperliquid.xyz` and `data.binance.vision` exists in CI and production; the test suite does **not** require it (fixtures).
- A2. MyFundedPerps does not publish a public trading-account API (none found as of 2026-11-27). Integration is therefore rule profiles + simulator + CSV statements, not a live account link.
- A3. The platform is used for research; it holds no custody and sends no orders.
