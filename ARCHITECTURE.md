# Pajoru — Architecture

Status of this document: **living specification**. Sections describe what is built, and say so explicitly when something is planned but not yet implemented. The authoritative per-module status lives in [PROJECT_STATUS.md](PROJECT_STATUS.md).

---

## 1. Purpose

Pajoru is an open-source research platform for perpetual-futures and crypto markets. It helps a user:

1. **Understand** how a market behaves (volatility, correlation, regimes, anomalies, seasonality).
2. **Investigate** unusual periods with traceable evidence.
3. **Reproduce** historical conditions without look-ahead bias.
4. **Experiment** with alternative scenarios and strategy hypotheses, with honest statistics.
5. **Control risk** against concrete rule sets (e.g. prop-firm evaluations such as MyFundedPerps).

It is a research instrument, not a signal service. It never presents a simulation or an estimate as a prediction.

## 2. The epistemic contract

Every analytical value that leaves the engine carries an **epistemic status**. This is the single most important design rule and it is enforced in code (`nexus.core.epistemics`), in API schemas and in the UI (a badge on every number).

| Status        | Meaning                                                              | Example                                   |
|---------------|----------------------------------------------------------------------|-------------------------------------------|
| `observed`    | Raw data as delivered by a provider, after validation.               | BTCUSDT 1h close on 2024-01-01 00:00 UTC  |
| `calculated`  | Deterministic function of observed data. Same input → same output.   | 30-day close-to-close volatility          |
| `estimated`   | Statistical estimate with sampling uncertainty (CI or SE attached).  | GARCH(1,1) persistence, HMM regime prob.  |
| `hypothesis`  | A claim proposed for testing. Not established.                       | "Funding spikes precede reversals"        |
| `simulated`   | Output of a stochastic model under stated assumptions and seed.      | Monte Carlo 95th percentile drawdown      |
| `unknown`     | Information the system does not have. Stated, never filled in.       | Cause of an anomaly with no matched event |

Each result envelope (`Result[T]`) also carries: `method`, `parameters`, `data_snapshot` (content hashes of the input series), `limitations`, `computed_at`, `engine_version`.

## 3. System context

```mermaid
flowchart LR
  subgraph Users
    R[Researcher / Trader]
    D[Developer]
  end
  subgraph Pajoru["Pajoru (modular monolith)"]
    W[Web app<br/>Next.js]
    A[API<br/>FastAPI REST + WS]
    K[Worker<br/>job queue]
    E[(PostgreSQL<br/>+ TimescaleDB)]
    C[(Redis<br/>rate limit, cache)]
    O[(Object store<br/>raw archives, reports)]
  end
  subgraph Providers["Public data providers"]
    B[Binance public data archive<br/>data.binance.vision]
    H[Hyperliquid info API<br/>api.hyperliquid.xyz]
    F[User files<br/>CSV statements]
  end
  L[LLM provider<br/>optional]
  R --> W --> A
  D -->|SDK / REST / WS| A
  A --> E
  A --> C
  K --> E
  K --> O
  K --> B
  K --> H
  A --> F
  K -.optional.-> L
```

## 4. Architectural style

**Modular monolith.** One Python package (`nexus`) with one module per system, one API process, one worker process. Modules talk through Python interfaces, not the network. A module may only be split into a service when a measured requirement justifies it (documented in [DECISIONS.md](DECISIONS.md), ADR-001).

Layering inside the backend (imports only point downwards):

```
api/            HTTP + WebSocket adapters, auth, rate limiting      (System 10)
services        dna, twin, timemachine, butterfly, investigator,
                risk, events, quant, memory, control, network      (Systems 01–09, 11, 12)
data/           providers, registry, quality, point-in-time store
core/           epistemics, hashing, time, errors, numerics (pure, no I/O)
db/             SQLAlchemy models, sessions, migrations
```

`core` and the analytical kernels (`dna/*.py`, `risk/metrics.py`, `butterfly/models.py`, `quant/stats.py`, …) are **pure functions on numpy arrays**. They do no I/O, which makes them fast to test, deterministic, and reusable from the SDK and notebooks.

## 5. Repository layout

```
backend/                  Python 3.12+ package `nexus`
  src/nexus/
    core/                 epistemic types, hashing, time, errors
    db/                   models, engine, Alembic migrations
    data/                 providers (synthetic, binance_archive, hyperliquid, csv), registry, quality, PIT store
    dna/                  System 01 — Market DNA
    twin/                 System 02 — Market Twin (network computation)
    timemachine/          System 03 — Financial Time Machine
    butterfly/            System 04 — Butterfly Engine
    investigator/         System 05 — AI Market Investigator (agents, LLM layer, verifier)
    risk/                 System 06 — Risk Intelligence (metrics, rule engine, prop profiles)
    events/               System 07 — Event Intelligence
    quant/                System 08 — Quant Laboratory
    memory/               System 09 — Market Memory
    api/                  System 10 — REST/WS API, auth, rate limiting, usage
    control/              System 11 — Control Center
    network/              System 12 — Research Network
    jobs/                 background job queue + worker
  tests/                  unit, property, integration, contract, migration tests
frontend/                 Next.js app (design system + 12 system views)
sdk/python/               `nexus-sdk` Python client
sdk/typescript/           `@nexus-omega/sdk` TypeScript client
docs/                     risk register, methodology notes, runbooks
infra/                    Dockerfiles, compose, CI helpers
```

## 6. Data architecture

### 6.1 Storage

| Store                  | What                                                                 | Why |
|------------------------|----------------------------------------------------------------------|-----|
| PostgreSQL 16          | Metadata, users, experiments, events, memory, audit, jobs            | Relational integrity, `SKIP LOCKED` job queue |
| TimescaleDB (optional) | `bars` and `funding_rates` become hypertables when the extension exists | Chunked time-series storage and compression at scale |
| SQLite                 | Zero-setup local mode and the fast test suite                        | `pip install` → working platform |
| Redis (optional)       | Distributed rate limiting                                            | Correct limits across several API processes |
| Object store           | Raw provider archives (verified zips), exported reports              | Provenance: the exact bytes we ingested |

Timestamps are stored as **UTC epoch milliseconds (`BIGINT`)**. No naive datetimes exist anywhere in the engine. The API returns both ISO-8601 (UTC, `Z`) and epoch ms.

### 6.2 Series and provenance

A **series** is `(provider, symbol, resolution, kind)` where `kind ∈ {ohlcv, funding}`. For each series we record the metadata required by the directive: provider, time zone (always UTC after normalisation, source zone recorded), asset, asset class, resolution, licence/terms reference, update frequency, `synthetic` flag, first/last timestamp, row count, **expected vs. actual observations** (missing bars), and a **quality report**.

Each ingestion run stores: source URLs, provider checksums (Binance publishes SHA-256 per archive file, which we verify before parsing), rows inserted/updated, and the archive object key.

A **data snapshot** is the SHA-256 of the canonical serialisation of a series slice `[start, end]`. Every experiment, simulation and report records the snapshot hashes of its inputs. Re-running later and getting a different hash proves the data changed (revision, backfill) — the reproducibility verifier reports this instead of silently producing a different answer.

### 6.3 Quality checks (per ingestion and on demand)

- Duplicate timestamps, non-monotonic timestamps, off-grid timestamps.
- Missing observations versus the expected grid for the resolution.
- OHLC consistency (`low ≤ min(open, close) ≤ max(open, close) ≤ high`, prices > 0).
- Zero-volume bars (common in early Hyperliquid history).
- Extreme jumps (robust z-score of log returns) flagged, **not removed** — anomalies are research objects.

The result is a `QualityReport` with counts, examples and a 0–100 score. Scores are reported, never used to silently drop data.

### 6.4 Synthetic data

`SyntheticProvider` generates multi-asset markets from a documented process: a Markov regime switch (calm / stressed) driving GARCH-like volatility, a correlated factor structure, Student-t innovations, intraday seasonality, and **injected anomalies with ground truth**. It exists for tests and offline demos. Every synthetic series has `synthetic = true`, the provider name `synthetic`, and the UI shows a `SYNTHETIC` badge. Synthetic series can never be mixed with real ones in a single analysis without an explicit flag.

### 6.5 Point-in-time isolation

`PointInTimeView(as_of)` is the only way the Time Machine and the Quant Lab read data. It filters every query to `ts ≤ as_of` and raises `LookAheadError` on any access beyond the cursor. Documented events are visible at `known_at`, not at `occurs_at`: a scheduled event (e.g. a Bitcoin halving, predictable from block height) can appear as "upcoming"; an unscheduled event (e.g. an exchange collapse) only appears after it happened.

Every signal and rolling feature is subject to the **truncation-invariance test**: for a causal function `f`, `f(x[:t])[-1] == f(x)[t]` for all `t`. A hypothesis-based property test runs this on every registered feature. A feature that fails cannot be registered.

## 7. Backend modules

### System 01 — Market DNA (`nexus.dna`)

| Capability                | Method (implemented in pure numpy/scipy)                                                  |
|---------------------------|--------------------------------------------------------------------------------------------|
| Volatility                | Close-to-close, Parkinson, Garman–Klass, Rogers–Satchell, Yang–Zhang, EWMA (λ=0.94)          |
| Volatility clustering     | GARCH(1,1) MLE (persistence, half-life), Ljung–Box on squared returns, ACF of \|r\|           |
| Regimes                   | Gaussian HMM (Baum–Welch EM, Viterbi), 2–3 states, multiple restarts, BIC reported          |
| Anomalies                 | Volatility-adjusted robust z-scores (median/MAD), volume anomalies, CUSUM variance change   |
| Correlation               | Pearson, Spearman, rolling/EWMA, Ledoit–Wolf shrinkage, Fisher-z confidence intervals, lead–lag |
| Time-of-day               | Hour-of-day × weekday profiles of \|return\|, volume, volatility, with standard errors       |
| Fingerprint               | Standardised feature vector (vol, skew, kurtosis, Hill tail index, Hurst, ACF, seasonality) |
| Pattern comparison        | Nearest historical windows by fingerprint distance and by z-normalised path distance        |

Each function returns a `Result` with methodology and limitations text (e.g. "GARCH assumes symmetric response to shocks").

### System 02 — Market Twin (`nexus.twin`)

Builds time-indexed correlation networks: nodes = assets (vol, return, cluster), edges = correlations; Mantegna distance `d = √(2(1−ρ))`, minimum spanning tree, hierarchical clusters. 3-D coordinates come from classical MDS on the distance matrix, and successive snapshots are aligned with orthogonal Procrustes so the layout does not jump between frames. The frontend renders it with Three.js (instanced meshes, one draw call for nodes, one for edges).

### System 03 — Financial Time Machine (`nexus.timemachine`)

Replay sessions `(series, start, end, cursor, speed)` persisted and shareable. Frames contain only data at or before the cursor, point-in-time features, and events whose `known_at ≤ cursor`. Control: play / pause / seek / speed over a WebSocket, or stateless frame requests over REST. Period comparison aligns windows on relative time and normalises paths.

### System 04 — Butterfly Engine (`nexus.butterfly`)

Monte Carlo laboratory with explicit models: GBM, stationary block bootstrap (Politis–Romano), GARCH-filtered historical simulation, Merton jump-diffusion. Perturbations (vol multiplier, drift override, shock injection, correlation stress), one-at-a-time sensitivity (tornado), scenario comparison, Monte Carlo standard errors and confidence intervals, `numpy.random.Generator(PCG64(seed))` for reproducibility, and Markdown/JSON report export. Output status is always `simulated`.

**Prop Challenge Simulator** (MyFundedPerps integration): given a rule profile and a per-trade or per-day return model (from the user's own history, a Quant Lab experiment, or explicit assumptions), estimates P(pass), P(fail by daily loss), P(fail by max drawdown), and time-to-pass, as a function of risk per trade. Wilson intervals on every probability.

### System 05 — AI Market Investigator (`nexus.investigator`)

Eight agents: Data Investigator, Volatility Researcher, Correlation Analyst, Anomaly Investigator, Historical Researcher, Risk Analyst, Report Generator, Research Coordinator. Each agent declares the tools it may call (permission table enforced by the orchestrator), and writes structured outputs (Pydantic). Tools are deterministic analytics; their outputs are appended to an **evidence ledger** with IDs.

Hallucination safeguards:

1. The report is a list of **claims**; each claim must cite evidence IDs.
2. The **verifier** re-extracts every number, date and asset name from each claim and checks it against the cited evidence (with tolerance). Unsupported claims are flagged and removed from the "verified" view.
3. Forward-looking language ("will rise", "guaranteed") is rejected.
4. Historical causes can only be attributed to events that exist in the Event database; otherwise the cause is reported as `unknown`.
5. A grounding score (supported claims / total claims) is shown with every report.

LLM access goes through a provider-independent interface (`LLMProvider`) with: an offline deterministic provider (default, no network), an Anthropic provider (official `anthropic` SDK, JSON-schema structured output, server-side model fallback enabled), a fallback chain that always ends with the offline provider, timeouts, a monthly budget guard, and per-call token/cost accounting. Other vendors can be added by implementing `LLMProvider.complete`; none is shipped.

### System 06 — Risk Intelligence (`nexus.risk`)

Drawdown analytics (depth, duration, recovery), exposure (gross/net/leverage per asset), concentration (HHI, effective number of positions), position-sizing research (fixed fractional, volatility targeting, Kelly fraction with uncertainty), fee and slippage analysis, historical/parametric/Cornish–Fisher VaR and Expected Shortfall, worst historical windows, and a **rule engine** that evaluates account histories against rule profiles (static/trailing drawdown, daily loss limit with reset time zone, profit target, minimum trading days, consistency rule, max position). It reports breaches and **distance-to-breach** in currency units.

Account integration is **read-only**. It covers Hyperliquid public `info` endpoints by address (no keys involved), the official MyFundedPerps REST API (`GET` only; the key is used per request and never stored) and CSV statements.

### System 07 — Event Intelligence (`nexus.events`)

Event database with category, `occurs_at`, `known_at`, timestamp precision, source name and URL, verification status, and origin (`documented` / `detected` / `synthetic`). Event studies compute abnormal returns and abnormal volatility in configurable windows against a pre-event baseline, cross-asset reactions, and bootstrap significance. Seed events are limited to items with public primary sources and are marked with their verification status; the system never generates real-world events.

### System 08 — Quant Laboratory (`nexus.quant`)

Library of causal, parameterised signals (trend, mean-reversion, breakout, volatility targeting, funding carry), each passing the truncation-invariance test. Vectorised backtester with next-bar execution, commission per fill, slippage model and funding payments. Walk-forward optimisation, purged k-fold with embargo, Probabilistic and Deflated Sharpe Ratio, Probability of Backtest Overfitting (CSCV), bootstrap confidence intervals, cost-sensitivity and parameter-stability maps. Experiments are versioned, carry a reproducibility manifest and can be re-run bit-for-bit.

"Research notebooks" in the app are declarative, ordered analysis cells (no arbitrary code execution on the server). Full Jupyter workflows use the Python SDK.

### System 09 — Market Memory (`nexus.memory`)

Every finished experiment, simulation, investigation and replay session becomes a memory item with links to its evidence. Hypotheses are versioned with status transitions (`proposed → testing → supported | rejected | inconclusive`) and linked experiments. Search is hybrid: BM25 (lexical) plus latent semantic analysis (TF-IDF + truncated SVD); neural embeddings are an optional provider plug-in.

### System 10 — Global API and SDK (`nexus.api`)

REST (OpenAPI 3.1, generated), WebSockets for replay and job progress, API keys (hashed, scoped, revocable), cookie sessions with CSRF protection for the web app, token-bucket rate limiting (in-memory or Redis), per-key usage analytics, Python and TypeScript SDKs, contract tests against a frozen OpenAPI snapshot.

### System 11 — Nexus Control Center (`nexus.control`)

System status (DB, Redis, worker heartbeat), data-source freshness per series, model health (fit convergence, last fit), job monitor, audit log, usage metrics, grouped error reports (fingerprinted exceptions), user/role administration. `/metrics` in Prometheus format.

### System 12 — Nexus Research Network (`nexus.network`)

Publications are frozen research artefacts with a manifest. Anyone with access can **fork** or **verify** them: verification re-runs the manifest in the worker and compares the output hash. Reviews use a structured checklist. The leaderboard ranks by a research-quality score (reproduced verifications, out-of-sample evidence, multiple-testing correction, documented limitations, data quality, reviews) and explicitly **excludes returns**.

## 8. Cross-cutting concerns

- **Auth**: users (scrypt password hashes), roles `viewer < researcher < admin`, opaque session tokens (stored hashed), API keys with scopes. Every route declares its required role.
- **Jobs**: database-backed queue (`SELECT … FOR UPDATE SKIP LOCKED` on Postgres), retries with backoff, progress reporting, worker heartbeats. Embedded worker thread for single-process mode.
- **Logging**: JSON logs with request IDs and job IDs; secrets are redacted by a logging filter.
- **Errors**: one error envelope `{error: {code, message, details, request_id}}`; unhandled exceptions are fingerprinted into the error store.
- **Configuration**: environment variables (`NEXUS_*`) via pydantic-settings; no secret has a default value in production mode.
- **Determinism**: all stochastic code takes an explicit seed; results embed it.

## 9. Frontend

Next.js (App Router, TypeScript, Tailwind v4 tokens). Client-side data fetching with TanStack Query against the API through a same-origin rewrite (`/api/*`). Visualisation: D3 (heatmaps, histograms, fan charts, tornado, radar), TradingView Lightweight Charts (price; Apache-2.0 with attribution), Three.js (Market Twin). A single design system (tokens, components, status badges, loading/empty/error states) is shared by all twelve views.

## 10. Deployment

`docker compose up` runs TimescaleDB, Redis, API, worker and web. Local mode without Docker: `nexus serve` on SQLite. CI (GitHub Actions) runs lint, type checks, tests against Postgres/TimescaleDB and Redis service containers, dependency audits, frontend build, unit and end-to-end tests.

## 11. What Pajoru deliberately does not do

- It does not place orders or hold trading keys.
- It does not publish predictions, price targets or "signals".
- It does not scrape private systems or bypass provider terms.
- It does not rank people by trading profits.
