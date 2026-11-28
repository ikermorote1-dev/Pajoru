# Pajoru 0.1.0 — release notes

*2026-11-27*

Pajoru is an open-source research and simulation platform for perpetual-futures markets. Version 0.1.0 is the first complete release: twelve systems in a single modular backend, a web app, a versioned API with Python and TypeScript SDKs, Docker images and a CI pipeline.

## Highlights

- **Honest numbers.** Every value carries one of six epistemic statuses plus its provenance: method, parameters, input-data SHA-256, assumptions, limitations, seed and engine version. 22 method cards are public at `GET /api/v1/methods`.
- **No look-ahead, by construction.** Replay, backtests and indicators read through a point-in-time view. The guarantee is property-tested over random cursors and every signal is audited for truncation invariance.
- **Evidence-locked AI.** The Investigator's eight agents can only call permitted tools. The report can only cite the evidence ledger, and a verifier re-checks every number, date, asset and causal phrase. It runs fully offline. Claude (`claude-opus-5-5`, structured output) is optional.
- **Testing that punishes data mining.** Walk-forward isolation is asserted. The Deflated Sharpe counts every version you tried, PBO comes from combinatorially symmetric cross-validation, and costs and funding are included.
- **Prop-firm risk research.** A rule engine and an evaluation simulator for MyFundedPerps-style accounts, validated against the gambler's-ruin closed form. MyFundedPerps profiles are marked unverified, with their sources.
- **Reproducible research network.** Publications carry manifests. Anyone can re-run them, data drift is detected, and the leaderboard ranks research quality, never returns.

## Upgrade and installation

New installation: see the README quickstart (Docker Compose or local). The database schema is created by Alembic migrations. They run automatically and are safe to start from several containers at once.

## Known limitations

- Update (0.2.0): Pajoru reads MyFundedPerps accounts through the official API (read-only), and the plan profiles follow the official rules.
- The curated event database ends on 2025-12-10.
- The Anthropic provider has been tested with a mocked client only.
- The production stack (HTTPS through Caddy) is started and checked in CI, but has not yet run on a public server.

The full list, with what was verified where, is in [PROJECT_STATUS.md](../PROJECT_STATUS.md).
