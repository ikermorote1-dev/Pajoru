# Architecture Decision Records

Format: context → decision → consequences. Newest last.

## ADR-001 — Modular monolith

- **Context**: 12 systems, one team, no measured scaling requirement yet.
- **Decision**: One Python package with one module per system; one API process and one worker process. No microservices.
- **Consequences**: Simple deployment and refactoring; in-process calls between systems. A module can be extracted later if profiling shows a need (e.g. Monte Carlo workers).

## ADR-002 — Epistemic status on every result

- **Context**: The directive requires distinguishing observed data, calculations, estimates, hypotheses, simulations and unknowns.
- **Decision**: `Result[T]` envelope with a mandatory `status` enum, method, parameters, snapshot hashes and limitations. API schemas expose it; the UI renders a badge.
- **Consequences**: Slightly more verbose API payloads; impossible to return an unlabelled number from an analytics endpoint.

## ADR-003 — Epoch-millisecond UTC timestamps

- **Context**: Mixed providers (ms epochs), SQLite and Postgres, time-zone bugs are a top source of research errors.
- **Decision**: Store `BIGINT` epoch ms UTC. Convert at the edges only.
- **Consequences**: Portable, unambiguous, index-friendly. TimescaleDB hypertables use integer time with an explicit chunk interval.

## ADR-004 — Pure analytical kernels

- **Context**: Analytics must be testable, deterministic and reusable from notebooks.
- **Decision**: Kernels are pure functions on numpy arrays; I/O lives in services and adapters.
- **Consequences**: Property-based tests are cheap; the same code powers API, worker and SDK examples.

## ADR-005 — Database-backed job queue instead of Celery/RQ

- **Context**: Heavy work (ingestion, Monte Carlo, walk-forward, verification) must run off the request path. Adding a broker adds an operational dependency.
- **Decision**: `jobs` table with `SELECT … FOR UPDATE SKIP LOCKED` on Postgres, single-worker semantics on SQLite, heartbeats and visibility timeouts.
- **Consequences**: One less moving part; throughput is sufficient for research workloads (tens of jobs per second). Revisit if queue depth requires it.

## ADR-006 — Offline deterministic LLM provider as default

- **Context**: The AI Investigator must work without keys, in CI and for reproducibility; LLMs can hallucinate.
- **Decision**: Default provider builds plans and narratives deterministically from the evidence ledger. An Anthropic provider is optional and goes through the same structured-output and verification path; other vendors can be added behind the same `LLMProvider` interface (none is shipped).
- **Consequences**: The system is fully functional offline; LLM mode improves language and planning, not facts.

## ADR-007 — Real data from public archives, not committed to the repository

- **Context**: Credibility needs real data; redistribution terms are unclear.
- **Decision**: `nexus demo --real` and `nexus ingest` download from the official Binance public data archive (SHA-256 verified) and the Hyperliquid info API. Tests use synthetic data plus small recorded response fixtures.
- **Consequences**: Reproducible downloads with checksums; repository stays small and licence-clean.

## ADR-008 — MyFundedPerps integration through rule profiles and simulation

- **Context**: No public MyFundedPerps account API was found (2026-11-27). Third-party listings disagree on some numbers.
- **Decision**: Encode evaluation tiers as rule profiles with `source`, `retrieved_at`, `verified=false`; build a rule-compliance monitor and a Prop Challenge Simulator around them; accept CSV statements. Commission model uses the published 0.005 % per fill.
- **Consequences**: Useful immediately to MyFundedPerps traders without impersonating or scraping the firm; values must be confirmed by the user.

## ADR-009 — Declarative research notebooks

- **Context**: Executing user code on the server is a security risk.
- **Decision**: In-app notebooks are ordered cells that call whitelisted analyses with parameters. Arbitrary code runs client-side in the user's own Jupyter via the SDK.
- **Consequences**: No server-side code execution surface; notebooks are fully reproducible from their manifest.

## ADR-010 — Next.js with client-side data fetching through a same-origin rewrite

- **Context**: Dashboards are interactive and data-heavy; cookie auth must be same-origin.
- **Decision**: Next.js App Router, mostly client components with TanStack Query; `/api/*` rewritten to the FastAPI backend.
- **Consequences**: Simple auth (httpOnly cookie, CSRF header), API remains the single source of truth.
