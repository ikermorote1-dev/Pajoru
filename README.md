# Pajoru

An open-source research and simulation platform for perpetual-futures markets. Twelve integrated systems take you from data to a defensible conclusion. You measure how a market behaves, replay history without look-ahead, simulate alternative histories, test strategy hypotheses against data mining, check an account against prop-firm rules, and publish research that others can re-run.

**Every number carries its epistemic status** (`observed`, `calculated`, `estimated`, `hypothesis`, `simulated`, `unknown`). It also carries the method that produced it, the SHA-256 of the input data, the assumptions, the limitations and the seed.

> Research software. Simulated scenarios did not happen and are not forecasts. Nothing here is investment advice.

![Market DNA on real Binance data](docs/screenshots/market-dna.jpg)

## The twelve systems

| # | System | Question it answers | Core methods |
|---|--------|--------------------|--------------|
| 01 | **Market DNA** | How does this market behave? | Range-based volatility (Parkinson, Garman–Klass, Rogers–Satchell, Yang–Zhang), EWMA, GARCH(1,1) QML with standard errors and Ljung–Box, Gaussian HMM regimes (filtered vs smoothed), causal shock detection, variance breaks, seasonality (Kruskal–Wallis), behaviour fingerprint, historical analogs |
| 02 | **Market Twin** | How are assets coupled, and how does that change? | Mantegna distance, minimum spanning tree, hierarchical clusters, classical MDS refined by SMACOF, Procrustes-aligned timeline, absorption ratio; 3-D view in Three.js |
| 03 | **Financial Time Machine** | What was knowable at that moment? | Point-in-time view (no bar after the cursor; property-tested), causal indicators, events visible only once known (scheduled meetings shown as upcoming), reproducible sessions, period comparison, WebSocket playback |
| 04 | **Butterfly Engine** | What could have happened instead? | GBM, stationary block bootstrap, GARCH filtered historical simulation, Merton jumps; volatility and shock perturbations; one-at-a-time sensitivity with common random numbers; fixed seeds and result hashes |
| 05 | **AI Market Investigator** | Why did this happen, according to the evidence? | Eight agents with enforced tool permissions build an evidence ledger; the report may only cite it; a verifier checks every number, date, asset and causal phrase; works offline, Anthropic API optional |
| 06 | **Risk Intelligence** | Will this account survive its rules? | Prop-firm rule engine (static and trailing drawdown, daily loss with time-zone reset, consistency, minimum days), evaluation simulator (validated against gambler's ruin), VaR/ES (historical, Gaussian, Cornish–Fisher, bootstrap CI), drawdown episodes, Kelly with uncertainty |
| 07 | **Event Intelligence** | What did markets do around documented events? | Sourced event database with `occurs_at`/`known_at`, event studies with t-tests and a placebo test on random dates |
| 08 | **Quant Laboratory** | Does this strategy survive honest testing? | Causal signals with a leakage audit, next-bar execution with commission, slippage and funding, walk-forward, Probabilistic and Deflated Sharpe (counting every version tried), PBO via CSCV, bootstrap CIs |
| 09 | **Market Memory** | What have I already learned? | Auto-indexed results, hybrid BM25 + LSA search (local, no external model), immutable hypothesis versions |
| 10 | **Global API & SDK** | How do I build on it? | Versioned REST (119 operations, OpenAPI 3.1), WebSocket replay, scoped API keys, token-bucket rate limits, Python and TypeScript SDKs |
| 11 | **Control Center** | Is everything healthy? | Dependency checks, data freshness and checksums, model convergence, jobs, audit log, grouped errors, API usage |
| 12 | **Research Network** | Can anyone reproduce this? | Publication of reproducibility manifests, independent re-runs (`reproduced` / `data_drift` / `failed`), review checklist, leaderboard ranked by research quality, never by returns |

## Screens

All screenshots use real Binance USD-M data (2023-01 → 2026-10, archives SHA-256-verified).

| | |
|---|---|
| ![Market Twin](docs/screenshots/market-twin.jpg) | ![AI Investigator](docs/screenshots/investigator.jpg) |
| **Market Twin**: correlation network with MST and clusters, a Procrustes-aligned timeline, and layout stress reported | **AI Investigator**: 17 of 17 claims verified against cited evidence, offline provider |
| ![Prop Challenge Simulator](docs/screenshots/risk-simulator.jpg) | ![Butterfly Engine](docs/screenshots/butterfly.jpg) |
| **Risk Intelligence**: pass/fail probabilities by risk per trade under official MyFundedPerps rules | **Butterfly Engine**: block-bootstrap scenario, fan chart, VaR/ES with Monte Carlo standard errors |
| ![Financial Time Machine](docs/screenshots/time-machine.jpg) | ![Command](docs/screenshots/command.jpg) |
| **Time Machine**: what was visible at the cursor, causal indicators only | **Command**: data universe, the epistemic contract, methods registry |

## Quickstart

### Docker Compose

```bash
docker compose up -d --build                      # TimescaleDB, Redis, API, worker, web
docker compose --profile demo run --rm seed       # synthetic universe + real Binance archives (SHA-256 verified)
open http://localhost:3000                        # API docs: http://localhost:8000/api/v1/docs
```

The seed prints the demo credentials once. `docker-compose.yml` targets local use: read [SECURITY.md](SECURITY.md) before exposing it.

### On a server (HTTPS)

Needs a Linux server with Docker and a domain whose A record points at it.

```bash
git clone https://github.com/ikermorote1-dev/Nexus.git && cd Nexus
cp .env.example .env            # set NEXUS_DOMAIN, NEXUS_SECRET_KEY (openssl rand -hex 32), NEXUS_DB_PASSWORD
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile demo run --rm seed   # prints demo credentials once
```

Caddy obtains the certificate automatically. Only ports 80 and 443 are exposed. CI starts this same stack on every push: HTTPS, TimescaleDB, seed and login.

### Local development (Python 3.13, Node 22)

```bash
cd backend && python3.13 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
nexus demo                     # synthetic universe on SQLite; add --real for Binance archives
NEXUS_PUBLIC_READ=true nexus serve --port 8000

cd frontend && npm ci && npm run dev              # http://localhost:3000 (proxies /api to :8000)
```

PostgreSQL/TimescaleDB and Redis are optional (`NEXUS_DATABASE_URL`, `NEXUS_REDIS_URL`). Without them, Pajoru runs on SQLite with in-process rate limits.

## Data

| Source | Kind | Integrity |
|--------|------|-----------|
| Binance USD-M public data archive | Real hourly OHLCV and funding | Each monthly archive verified against its published SHA-256 before parsing |
| Hyperliquid `info` API | Real candles, funding, and read-only accounts **by public address** | No keys requested or stored |
| CSV upload | Your own OHLCV or trade statements | Validated (timestamps, OHLC consistency, gaps) and quality-scored |
| Synthetic generator | 8 assets, 2021–2025, hourly | Documented process (regimes, GARCH factor, jumps, volume spikes) with **ground truth**, so detectors can be scored |

Real and synthetic series are labelled everywhere and **never mixed** in one analysis.

## Architecture

```mermaid
flowchart LR
  subgraph Web["Next.js web app"]
    UI[12 system pages<br/>design system · charts · Three.js]
  end
  subgraph API["FastAPI modular monolith"]
    R[REST + WebSocket<br/>auth · CSRF · rate limits]
    S[Systems 01–12<br/>analytics · simulation · agents]
    E[Epistemic contract<br/>status · provenance · method cards]
  end
  W[Job workers]
  DB[(PostgreSQL / TimescaleDB<br/>or SQLite)]
  RD[(Redis)]
  OS[(Object store<br/>raw archives)]
  LLM[[LLM providers<br/>offline · Anthropic]]
  EXT[[Binance archive<br/>Hyperliquid info API]]
  UI -- "/api (same origin)" --> R --> S --> E
  S <--> DB
  R <--> RD
  W <--> DB
  W --> EXT
  W --> OS
  S --> LLM
```

Details: [ARCHITECTURE.md](ARCHITECTURE.md) · decisions: [DECISIONS.md](DECISIONS.md) · risks: [docs/RISK_REGISTER.md](docs/RISK_REGISTER.md).

## Using the API

```python
from nexus_sdk import NexusClient

nx = NexusClient("http://localhost:8000", api_key="nxk_…")
btc = nx.find_series("BTCUSDT")
garch = nx.garch(btc["id"])
print(garch.status, garch.value["persistence"], garch.provenance["limitations"])

report = nx.investigate("Why was BTC volatile and how did it move with ETH?")   # waits for the job
```

Long-running work (ingestion, experiments, investigations, verifications) runs as a background job, which you poll at `GET /api/v1/jobs/{id}` (the SDKs wait for you). Errors use one envelope: `{"error": {"code", "message", "details", "request_id"}}`. The interactive reference is at `/api/v1/docs`.

## AI Investigator and LLMs

By default, the Investigator uses a deterministic **offline provider**: no network, no key, reproducible. To let Claude plan and write the reports, set `NEXUS_LLM_PROVIDERS='["anthropic","offline"]'` and `NEXUS_ANTHROPIC_API_KEY`. The default model is `claude-opus-5-5` with structured JSON output and Anthropic's server-side model fallback enabled. A monthly budget guard (`NEXUS_LLM_MONTHLY_BUDGET_USD`) applies, and every call's tokens and cost are recorded. Whichever provider writes, the same verifier checks every claim against the evidence ledger.

## Bot Lab

The Bot Lab answers one question: *would this trading bot survive real costs?* It tests rule-based bots on stored market data. Three strategies are available: EMA crossover, Donchian breakout and RSI reversion, each with an ATR stop and a target.

How a test works:
- **Execution:** entries happen at the next bar after the signal. A bar that touches both the stop and the target counts as a stop.
- **Costs:** MyFundedPerps commission and hourly swap are charged on every trade.
- **Choosing parameters:** every combination is tried on the **first 60 %** of the history. The best one is then judged only on the **later 40 %**, which it never saw.
- **Verdict:** a Deflated Sharpe ratio accounts for how many combinations were tried. The verdict is *edge survived*, *inconclusive* or *no edge*.
- **Evaluation runs:** the chosen version runs through simulated evaluations with your rules, risk per trade and daily-loss reserve.

On real Binance data (8 perpetuals, 2023–2026, 4-hour bars), every built-in strategy looked profitable in training and failed out of sample. Catching that is the point of the lab.

![Bot Lab](docs/screenshots/bot-lab.jpg)

## Pass Map

The Pass Map answers: *how good do you need to be to pass these rules?* It is a heatmap. Each square is a win rate and a payoff (average win ÷ average loss). Its colour is the chance of passing the evaluation, from 800 simulated accounts that trade day by day under the plan's rules, with the daily-loss and drawdown checks after every trade.

What it shows:
- **Two lines.** The dashed line is break-even after costs. The solid line is where the chance of passing reaches your target (50 % by default). The gap between them is what the evaluation demands beyond not losing money.
- **Five layers.** Chance of passing, failing on the daily loss limit, failing on the drawdown floor, still trading at the end, and median days to pass.
- **Your position.** Type a win rate and payoff, connect a MyFundedPerps account (its own rules and trades), send a bot from the Bot Lab, or paste R-multiples. Pajoru marks the point and resamples your trades 400 times. The cloud shows where the same trades could land with other luck.
- **The numbers next to it.** Your chance of passing, the same simulation with your own R-multiples, the win rate you would need at your payoff, and the share of resamples that land in the passing zone.

All squares share the same random draws, so neighbouring squares differ because of the edge, not because of noise. A one-square map reproduces the Prop Challenge Simulator exactly (tested).

The EMA bot from the Bot Lab, on its real test period (571 trades, 33 % win rate, payoff 1.85), sits below break-even. At 0.25 % risk it needs a 49.6 % win rate for even odds under the Signature rules; none of the 400 resamples reaches the passing zone.

![Pass Map](docs/screenshots/pass-map.jpg)

## Risk Copilot

The Risk Copilot answers the question a prop trader asks all day: *what is the chance that I touch my loss limit before it resets tonight?* It shows that probability live for a MyFundedPerps account, read through the official API (read-only), refreshed every 5 seconds.

**How it works**
- **Inputs.** The account's equity and floors, its open positions, and the stops and targets in its working orders. Prices come from the public Hyperliquid feed; each market is checked to be within 3 % of the MyFundedPerps quote.
- **Simulation.** 2,000 paths, minute by minute, until midnight New York. The model is filtered historical simulation: the last three days of 1-minute returns, standardised by each market's EWMA volatility. Joint resampling keeps the correlations and fat tails, and the volatility evolves along each path.
- **Stops, targets and the floor** are checked every minute. A Brownian-bridge correction catches touches inside the minute; without it, the simulation undercounts breaches (tested against the exact reflection-principle answer).
- **Contribution of each position.** How much the probability falls if that position alone were closed, with the same random paths.
- **Test an order before you place it.** Pajoru adds the order and simulates again. It finds the largest size that keeps the breach risk under your target, by bisection with common random numbers. It never places orders.
- **Alerts.** A sound plays when the risk crosses your threshold, and desktop notifications are optional.
- **Account stream.** Pajoru listens to the MyFundedPerps account stream (WebSocket) to re-read positions the moment they change. Without the stream, it re-reads them every 20 s and says so on screen.

**Does it tell the truth?** Pajoru ran an out-of-sample calibration study on 6 Binance perpetuals, using 18 months of 1-minute data (108 SHA-256-verified archives). It drew 2,000 random situations: portfolios, stops, room and time to the reset. In each one the engine saw only the three days before; the outcome is what the next minutes actually did. 546 situations touched the floor. Results:

| Forecast | Brier ↓ | Skill ↑ | ECE ↓ | AUC ↑ | Calibration slope (1 = ideal) |
|---|---|---|---|---|---|
| **Risk Copilot** | **0.119** | **0.40** | 0.012 | **0.891** | **0.99** |
| Gaussian, constant volatility | 0.124 | 0.37 | 0.026 | 0.881 | 1.01 |
| Without the in-minute correction | 0.120 | 0.40 | **0.009** | 0.889 | 0.99 |
| Rule: loss at stops vs room | 0.539 | −1.72 | 0.539 | 0.626 | 0.20 |

When the copilot says 25 %, the floor was touched in 26 % of the cases; at 45 %, in 48 %. Every bin of the reliability diagram contains its forecast within the 95 % interval. Removing the in-minute correction gives a slightly lower calibration error but worse Brier score, log loss and AUC. The study covers crypto perpetuals only; reproduce it with `nexus calibrate-breach --workers 4 --out report.json`.

![Risk Copilot](docs/screenshots/risk-copilot.jpg)

**Mission Control** (`/mission`) puts every live number of the copilot on one terminal-style screen, with a full-screen mode. Every mark on it is computed, none is decoration:
- **Header and tickers.** Equity, room, breach risk, time to the reset, stream state and a UTC clock, plus a live ticker of positions and stops.
- **Charts.** The breach gauge with a risk tape of the session, and the simulated equity paths until the reset.
- **Risk orb.**
  - Nodes are the positions, with area proportional to notional.
  - Chords are the correlation of their 1-minute returns.
  - The outer ring is a radial histogram of where the 2,000 simulated paths end at the reset; bars below the floor are red.
- **Positions.** Which comes first for each position, stop or target, and its contribution to the risk.
- **Step log.** Each step of a refresh with its timing: GET requests, prices, market mapping, history, simulation and contributions.
- **Calibration and stream.** The calibration diagram and scoreboard, and the account stream's events.

![Mission Control](docs/screenshots/mission-control.jpg)

![Calibration of the Risk Copilot](docs/screenshots/risk-copilot-calibration.jpg)

## Trader Card

The Trader Card puts a MyFundedPerps account on one shareable 1200 × 630 card, the size of a social preview. Pajoru reads the account through the official API (read-only, `GET` only) and computes every figure from its own fills:
- **Chance of passing.** Simulated from the trader's own trades under the account's own rules, with its 95 % interval and the median days to pass.
- **Edge.** The result per trade with a bootstrap 95 % interval. It is called positive or negative only when the interval excludes zero; otherwise *not yet proven*. Under 20 trades: *too early to tell*.
- **Risk discipline.** How close the realized equity came to the daily-loss and drawdown floors, and the number of breaches.
- **Where you stand.** A small Pass Map with the account's point and its bootstrap cloud.
- **Facts.** Win rate, payoff, net result, commissions and other charges, best and worst market, best New York hour.
- **Fingerprint.** The SHA-256 of the fills read, in canonical JSON. The same fills give the same hash. It shows which data the card came from, not who computed it.

A sandbox card says *Sandbox · simulated balance* on its face. The account number is masked unless the owner chooses to show it.

**Sharing.** Download the card as PNG or copy it to the clipboard; both happen in the browser. A signed-in researcher can also publish it. Pajoru then computes the card on the server from the API and stores only the card: no key and no fills. The link (`/card/<id>`) works for anyone, without an account. Its preview image for X, Telegram and Discord is drawn on the server. The owner can delete the card at any time, and the link stops working.

## MyFundedPerps

Pajoru connects to a MyFundedPerps account through the firm's **official REST API**, in read-only mode. Paste an API key in Risk Intelligence → **Live account (API)**; a Read Only key is enough, and `fp_test_` keys reach sandbox accounts. Pajoru then shows:
- equity;
- how much of today's loss limit is left (it resets at midnight New York);
- room to the static drawdown floor and profit still needed;
- the account's own rules.

One click simulates the evaluation under those rules. **Analyse my trading history** reads the account's fills and shows:
- every trade, rebuilt from the fills;
- commissions and swap;
- where you win and lose, by market, side, New York hour and weekday;
- the closest you came to each loss floor;
- with 20 trades or more, your evaluation odds simulated from your own results. Pajoru only sends `GET` requests, and it never stores or logs the key. A self-hosted instance can set `NEXUS_MFP_API_KEY` instead; that server key is used only for administrators, and never for publishing a Trader Card.

The plan profiles (Select, Prime, Signature, Elite with a 3% daily loss limit, Elite with none) follow the firm's [official rules documentation](https://docs.myfundedperpetuals.com/guides/challenges-and-rules.md), retrieved on 2026-11-28. An account's own rules, read through the API, take precedence.

![Live MyFundedPerps account](docs/screenshots/mfp-live-account.jpg)

![Trading history from the API](docs/screenshots/mfp-history.jpg)

## Quality

Lint, strict typing, about 340 backend and SDK tests on SQLite and on TimescaleDB with Redis, frontend unit tests, Playwright end-to-end flows, dependency audits and Docker builds all run in CI. What ran where, and what has not been tested, is recorded in [TESTING.md](TESTING.md) and [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Documentation

[PROJECT_STATUS.md](PROJECT_STATUS.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [ROADMAP.md](ROADMAP.md) · [DECISIONS.md](DECISIONS.md) · [TESTING.md](TESTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [release notes](docs/RELEASE_NOTES.md)

## License

[Apache License 2.0](LICENSE). Third-party notices: [NOTICE](NOTICE).
