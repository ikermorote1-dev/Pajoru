# Roadmap and Implementation Plan

Each system is specified with purpose, inputs/outputs, dependencies, failure modes and **measurable acceptance criteria** before it is built. A system is *done* only when its criteria pass in the automated test suite and through the real data path (not a placeholder). Current status: [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Stages

| Stage | Scope | Exit gate |
|-------|-------|-----------|
| A | Audit, architecture, risk register, plan | Documents merged |
| B | Backend foundation, data layer, auth, jobs, CI, design system | Tests green; `nexus serve` works on SQLite and Postgres; real data ingested |
| C | Market DNA, Risk Intelligence, Event Intelligence, Quant Lab | Acceptance criteria C-* pass |
| D | Market Twin, Time Machine, Butterfly Engine | Acceptance criteria D-* pass |
| E | AI Investigator, Market Memory | Acceptance criteria E-* pass |
| F | API/SDK, Control Center, Research Network | Acceptance criteria F-* pass |
| G | Hardening: security, performance, accessibility, e2e | Audit reports in `docs/` |
| H | Release: README, diagrams, screenshots, demo dataset, guides | Tagged release |

---

## Specifications and acceptance criteria

### Data layer (Stage B)

- **Purpose**: Ingest, validate, store and serve market series with full provenance.
- **Inputs**: provider + symbol + resolution + range; CSV files.
- **Outputs**: `series`, `bars`, `funding_rates`, `ingestion_runs`, `QualityReport`, snapshot hashes.
- **Dependencies**: DB, object store, network (providers only).
- **Failure modes**: provider down (retry, then fail the run with reason), checksum mismatch (reject file), schema change (parse error with sample row), partial month (ingest what exists, record missing count).
- **Acceptance**:
  - B-1 Binance archive files are rejected when the SHA-256 does not match the published `.CHECKSUM`.
  - B-2 Both header and header-less Binance CSV layouts parse to identical bars.
  - B-3 Re-ingesting the same range is idempotent (row count and snapshot hash unchanged).
  - B-4 Quality report detects every injected defect in a defect fixture (duplicates, gaps, OHLC violations, zero volume, jumps): recall = 100 %.
  - B-5 Synthetic series are flagged `synthetic=true` end-to-end (DB → API → UI badge).
  - B-6 Snapshot hash is invariant to row order and changes when any value changes.

### C-1 Market DNA (System 01)

- **Purpose**: Quantify behaviour: volatility, clustering, regimes, anomalies, correlation, seasonality, fingerprint, similarity.
- **Inputs**: one or more series, window, resolution. **Outputs**: `Result` envelopes with methodology and limitations.
- **Failure modes**: too few observations (explicit `insufficient_data` result), optimiser non-convergence (flag + fallback estimate), constant series (zero variance handled).
- **Acceptance**:
  - Volatility estimators recover σ of a simulated GBM within 5 % (n = 20 000).
  - GARCH(1,1) recovers (ω, α, β) of a simulated process within tolerance (α, β ± 0.05).
  - HMM recovers the state sequence of a simulated 2-regime process with ≥ 90 % accuracy.
  - Anomaly detector finds ≥ 90 % of injected shocks with precision ≥ 80 % on synthetic data.
  - Every causal rolling feature passes the truncation-invariance property test.
  - Ledoit–Wolf covariance is positive definite for n_assets > n_obs.

### C-2 Risk Intelligence (System 06)

- **Purpose**: Measure risk of an account or strategy and monitor rule compliance.
- **Inputs**: equity curve and/or fills; rule profile. **Outputs**: metrics, breach list, distance-to-breach, health score.
- **Failure modes**: unordered fills (sorted + warning), missing prices (position marked unknown), unverified profile (warning attached).
- **Acceptance**:
  - Max drawdown, duration and recovery match hand-computed fixtures exactly.
  - Historical VaR/ES match `numpy.quantile` definitions; Cornish–Fisher reduces to Gaussian VaR when skew = kurtosis excess = 0.
  - Rule engine: daily loss limit respects the profile's reset time zone; static vs trailing drawdown fixtures produce the documented breach times.
  - Hyperliquid read-only adapter parses recorded `clearinghouseState` and `userFills` fixtures.

### C-3 Event Intelligence (System 07)

- **Purpose**: Store documented events and measure market behaviour around them.
- **Acceptance**:
  - Every seed event has a source name, `occurs_at`, `known_at` and precision; a test fails if any is missing.
  - Event study on synthetic data with an injected shock at a known event time detects significant abnormal volatility (p < 0.01) and none on placebo dates at the nominal rate (± tolerance).
  - Point-in-time: unscheduled events are invisible before `known_at`.

### C-4 Quant Laboratory (System 08)

- **Purpose**: Test strategy hypotheses honestly.
- **Acceptance**:
  - Backtester: a signal known only at bar *t* is executed at *t+1*; a test with a "perfect foresight" signal shifted correctly yields no impossible returns.
  - PSR reduces to the closed form for normal returns; PSR is calibrated under the null (≈ 5 % of noise series exceed 0.95); DSR deflates the best of 50 noise strategies (naive PSR flags > 50 % of them, DSR ≤ 10 %). *Revised during implementation*: the original criterion ("match published worked examples") was replaced by these calibration tests, because no worked example was transcribed into a fixture.
  - PBO of pure-noise strategies ≈ 0.5 (± 0.15) over a large grid.
  - Walk-forward never uses test-window data for parameter selection (asserted by instrumentation).
  - Experiment re-run with the same manifest reproduces the result hash.

### D-1 Market Twin (System 02)

- **Acceptance**: MST has n−1 edges and is connected; classical MDS reproduces Euclidean configurations exactly and reaches stress < 0.2 when the correlation structure is low-dimensional; the stress of every snapshot is reported, because noisy high-dimensional correlation structures cannot be embedded faithfully in 3-D (finding during implementation: stress ≈ 0.55 for a 2-factor model with strong idiosyncratic noise); *added after the UI review*: the classical solution is refined by SMACOF stress majorisation, which never increases stress (tested) and stops nearly equicorrelated groups collapsing onto one point (equicorrelated test case: stress 0.40 → 0.18; real 8-asset demo, 60-day frames: 0.27 → 0.17 on the latest frame); Procrustes alignment reduces frame-to-frame node displacement versus unaligned layouts; frontend renders 200 nodes at ≥ 50 fps on a mid-range laptop (manual check, recorded in TESTING.md).

### D-2 Financial Time Machine (System 03)

- **Acceptance**: no frame contains a bar with `ts > cursor` (property test over random cursors); replay sessions round-trip through the API; WebSocket play/pause/seek/speed commands produce the expected frame sequence in an integration test; period comparison aligns lengths and normalises to 1.0 at start.

### D-3 Butterfly Engine (System 04)

- **Acceptance**: same seed → identical output hash; GBM terminal distribution matches the analytical mean and variance within MC error; bootstrap preserves the empirical return distribution's first two moments; Prop Challenge Simulator matches a closed-form gambler's-ruin probability for the symmetric random-walk special case; reports contain methodology, assumptions, seed and the "simulated, not a forecast" disclaimer.

### E-1 AI Market Investigator (System 05)

- **Acceptance**: runs end-to-end with the offline provider and no network; every claim in a report cites ≥ 1 evidence ID; the verifier rejects a claim with a fabricated number, a date outside the data range, an unknown asset, or forward-looking language (unit tests); tool permission violations raise and are logged; provider failure falls back to the next provider and the run records it; token and cost accounting are stored per call.

### E-2 Market Memory (System 09)

- **Acceptance**: completed experiments/simulations/investigations are auto-indexed; hybrid search ranks the exact-title document first on a fixture corpus; hypothesis versions are immutable and transitions are validated.

### F-1 API and SDK (System 10)

- **Acceptance**: OpenAPI snapshot contract test; API key auth with scopes (403 on missing scope); rate limiter returns 429 with `Retry-After`; Python SDK and TypeScript SDK integration tests pass against a live test server; WebSocket replay works through the SDK.

### F-2 Control Center (System 11)

- **Acceptance**: status endpoint reports DB/worker/Redis health accurately when each dependency is stopped (integration test); audit log records every mutating request with principal and request ID; unhandled errors are grouped by fingerprint.

### F-3 Research Network (System 12)

- **Acceptance**: publish → verify → result `reproduced` for an unchanged manifest; modifying underlying data yields `data_drift`; leaderboard ordering depends only on quality components (test asserts returns do not affect score).

---

## Milestones

| Milestone | Content | Status |
|-----------|---------|--------|
| M1 | Foundation + data layer + Market DNA slice through API and UI | done |
| M2 | Risk Intelligence with MyFundedPerps profiles + Prop Challenge Simulator | done; official rules and live account API since 0.2.0 |
| M3 | Events + Quant Lab | done |
| M4 | Twin + Time Machine + Butterfly | done |
| M5 | Investigator + Memory | done |
| M6 | API/SDK + Control Center + Research Network | done |
| M7 | Hardening + release | v0.1.0 released; open items in PROJECT_STATUS.md |

## External dependencies and costs

| Dependency | Cost | Required? |
|------------|------|-----------|
| Binance public data archive | Free, no key | Optional (real data) |
| Hyperliquid info API | Free, no key, rate-limited by provider | Optional (real data, read-only accounts) |
| PostgreSQL / TimescaleDB / Redis | Free (self-hosted) | Optional (SQLite + memory fallback) |
| LLM API (Anthropic) | Pay per token; monthly budget guard (`NEXUS_LLM_MONTHLY_BUDGET_USD`) | Optional (offline provider is default) |
| GitHub Actions | Free tier for public repos | CI |
