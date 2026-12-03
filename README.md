# Pajoru

**Pajoru helps MyFundedPerps traders pass their evaluation without blowing the account.**

An evaluation is lost to its rules as often as to bad trades: one bad run on the wrong day hits the daily limit, and a risk that is fine at the start is too large near the floor. Pajoru reads your account through the official API (read-only) and answers the three questions that decide an evaluation:

| Question | Where | What you get |
|---|---|---|
| Will I hit today's loss limit? | Desk, Breach risk | The chance of touching the floor before midnight New York, from your positions and stops |
| How much should I risk on the next trade? | Risk policy | The exact risk, in % and dollars, from your equity, today's result and the days left |
| What do the rules actually require? | Pass map | The win rate and payoff your plan demands, and where your own trades put you |

**And before every order, one answer:** the [pre-trade gate](#pre-trade-gate) says GO, RESIZE or BLOCK, with the reasons. It runs on the Desk, behind the API, inside the sandbox bot and as an MCP tool for AI agents, so Pajoru is the risk layer other tools call, not one more dashboard.

**The evidence, not promises:**

- **Sizing alone changes the odds.** With the same edge (42 % win rate, payoff 1.8) on the Signature rules, risking a fixed 0.75 % passes 52.5 % of the time; following the risk policy passes 71.2 %.
- **It holds when you only estimate your edge.** In 240 simulated trader histories (30 to 120 trades each), the policy was never more than 1 point behind the best fixed risk chosen from the same trades, and was ahead by +9 to +23 points on average.
- **The breach forecast is calibrated.** On 2,000 out-of-sample situations it scores Brier 0.119 and AUC 0.891; when it says 25 %, the floor was touched 26 % of the time.

**Watch the 1:50 film:** [docs/demo/pajoru-demo.mp4](docs/demo/pajoru-demo.mp4) (the real app on the demo account: the problem, the pre-trade gate, trade replay, risk policy, discipline checks, MCP and the evidence).

**Try it in a minute:** open **[pajoru.onrender.com](https://pajoru.onrender.com)** and press **Try the demo** (free hosting: the first visit after a quiet spell can take about a minute to wake up). It replays a real MyFundedPerps sandbox account recorded on 29 November 2026, so every page works without a key; prices stay live. With your own account, paste a read-only key once: the server holds it and every page uses the same connection.

Pajoru never places orders, labels every simulated number as simulated, and is not investment advice.

![Desk](docs/screenshots/desk.jpg)

## What's in it

For your evaluation:

- **Desk** (`/mission`): the pre-trade gate (GO, RESIZE or BLOCK for an order before you send it), and four numbers on top, refreshed on their own: how much you can still lose today, the chance of hitting that limit before the reset, what to risk on the next trade (in % and dollars) and your chance of passing from here. It uses your own trades from the first one, and if they lose money after costs it tells you to stop instead of giving a size. Below them: equity, room to each floor, open positions and the chance of breaching before the reset, refreshed every 5 seconds. Below it, from the account's own fills: P&L since the start and today, fill activity by market and hour, markets ranked by your edge (t-statistic), recent fills, a Kalman filter on R that shows whether the edge is changing, exposure through time, and the risk policy's chance of passing after each trade.
- **Breach risk** (`/copilot`): the same estimate step by step, with a "what if I add this order" check and the largest size that keeps the risk under your limit.
- **Trade replay** (`/trade-replay`): your own past trades, same order and same result in R, at the size Pajoru would have advised before each one, knowing only the trades closed by then. Both equity paths against the rules, where each ended, where the dollar difference comes from, and a CSV of every decision. Hypothetical, and labelled so.
- **Risk policy** (`/policy`): how much to risk on the next trade given your equity, today's result and the days left, solved exactly for the plan's rules. It also prices the evaluation: attempts and expected cost to get funded with the policy and with a fixed risk, and what the key's accounts have cost and paid out (`GET /v1/account-summary`).
- **Account & rules** (`/risk`): the account's rules, today's room, trading history rebuilt from fills, discipline checks (quick re-entries after a loss, sizing up after losses, losing streaks), and an evaluation simulator.
- **Pass map** (`/pass-map`): a heatmap of the chance of passing for every win rate and payoff, with your own trades placed on it.
- **Trader card** (`/card`): a 1200 × 630 image summarising an account, which you can download or publish as a link.

Before you trade:

- **Bot tester** (`/bot-lab`): three rule-based bots, tuned on the first 60 % of the data and judged on the last 40 %.
Research pages, out of the menu and still reachable by URL:

- **Backtests** (`/quant`): walk-forward tests with deflated Sharpe ratios and probability of overfitting.
- **Volatility & regimes**, **Correlations**, **Replay**, **Scenarios**, **Events**, **Investigator**: analysis pages on stored market data. Replay never shows a bar after the cursor.

## Pre-trade gate

One check before an order is sent, with one answer: **GO**, **RESIZE** (to a size it gives) or **BLOCK**, and every reason with its numbers. The same check runs on the Desk, behind an API, inside the sandbox bot and as an MCP tool, so a person, a bot and an AI agent all ask the same question before they trade.

| Check | Fails when | Then |
|---|---|---|
| Stop attached | the order has no stop, so its loss is not capped | BLOCK |
| Room left today | a stop-out alone would take today's room to the floor | BLOCK |
| Edge after costs | the trades so far lose money after costs (fewer than 20 are topped up with a stated edge) | BLOCK |
| Risk policy | the policy advises skipping from where the account stands | BLOCK |
| Breach before the reset | with the order, the simulated chance of touching the floor before midnight New York is above your limit | RESIZE to the largest size under it, or BLOCK |
| Size against the policy | the loss at the stop is more than 25 % above the policy's risk | RESIZE to the policy's risk |

![Pre-trade gate](docs/screenshots/pre-trade-gate.jpg)

`mode: "limits"` keeps only the stop, room and breach checks. On the demo account every order is blocked: its 17 recorded trades lose 0.23 R a trade after costs.

**API**

```bash
TOKEN=$(curl -s -X POST https://pajoru.onrender.com/api/v1/risk/mfp/connect -H 'content-type: application/json' \
  -d '{"api_key":"demo"}' | jq -r .connection)
curl -s -X POST https://pajoru.onrender.com/api/v1/risk/gate -H 'content-type: application/json' \
  -d "{\"api_key\":\"$TOKEN\",\"order\":{\"market_id\":\"binance|BTCUSDT\",\"side\":\"buy\",\"size\":0.05,\"stop_pct\":2}}" | jq .gate
```

**AI agents (MCP).** [`sdk/mcp/pajoru_mcp.py`](sdk/mcp/pajoru_mcp.py) is a one-file MCP server with four tools: `check_order`, `account_today`, `find_market` and `trade_replay`. Its instructions tell the agent to call `check_order` before any order and to respect BLOCK and RESIZE. It cannot trade.

```json
{"mcpServers": {"pajoru": {"command": "python", "args": ["/path/to/sdk/mcp/pajoru_mcp.py"],
  "env": {"PAJORU_URL": "https://pajoru.onrender.com", "MFP_API_KEY": "fp_test_..."}}}}
```

Install with `pip install "mcp>=1.20" httpx`. Without `MFP_API_KEY` it uses the demo account.

**Bots.** `python bots/mfp_bot.py --gate https://pajoru.onrender.com` asks the gate before every entry: it skips on BLOCK, sends the suggested size on RESIZE, and places nothing when the gate cannot answer (it fails closed).

## Trade replay

The demo account's 17 real trades, replayed at the size the policy would have advised before each one. The policy knew only the trades closed by then; once they lost money after costs it stopped. Hypothetical: it did not happen.

![Trade replay](docs/screenshots/trade-replay.jpg)

## Breach risk

The estimate is a simulation, not a formula. For each open position Pajoru takes the last three days of 1-minute returns, scales them by an EWMA volatility (half-life 6 hours), and resamples them in blocks so that correlations and fat tails survive. It runs 2,000 paths minute by minute until the reset, checks every stop, target and the loss floor along the way, and adds a Brownian-bridge correction for touches that happen inside a minute.

I checked it against what actually happened. On 6 Binance perpetuals with 18 months of 1-minute data (108 archives, each verified against its SHA-256), I drew 2,000 random situations: a portfolio, stops, room to the floor, time to the reset. The model saw only the three days before each one. 546 of them touched the floor.

| Model | Brier (lower is better) | Skill | ECE | AUC | Slope (1 is ideal) |
|---|---|---|---|---|---|
| Pajoru | 0.119 | 0.40 | 0.012 | 0.891 | 0.99 |
| Gaussian, constant volatility | 0.124 | 0.37 | 0.026 | 0.881 | 1.01 |
| Without the in-minute correction | 0.120 | 0.40 | 0.009 | 0.889 | 0.99 |
| Rule of thumb: loss at stops vs room | 0.542 | −1.73 | 0.542 | 0.628 | 1.60 |

When it said 25 %, the floor was touched 26 % of the time; at 45 %, 48 %. The study covers crypto perpetuals, 103 of the 109 markets MyFundedPerps listed on 29 November 2026; the other 6 (stocks, indices, oil) use the same model uncalibrated. Rerun it with `nexus calibrate-breach --workers 4 --out report.json`.

The account stream (WebSocket) is used when available to re-read positions the moment they change. Otherwise positions are re-read every 20 seconds and the page says so.

![Breach risk](docs/screenshots/breach-risk.jpg)

The lower half of the Desk, built from the sandbox account's real fills (17 trades):

![Desk account panels](docs/screenshots/desk-account.jpg)

## Risk policy

Most traders risk the same amount on every trade. The rules don't treat every trade the same: one loss near the daily floor ends the evaluation, and one win near the target finishes it. The risk policy works out what to risk in each situation.

It treats the evaluation as a sequence of decisions. The state is your equity, your equity when the day started, the trades left today and the day. Starting from the last day you allow and working backwards (dynamic programming), it computes for every state the chance of passing under each risk level, from skipping the trade to 3 %, and keeps the best. The answer is a map: what to risk at any equity on any day, and within the day as losses or gains build up.

The equity grid introduces some error, so the policy is then run in a simulation with exact equity and the exact rules. Both numbers are shown.

Example on the Signature rules ($100,000, 10 % target, 6 % static drawdown, 3 % daily limit) with a 42 % win rate, payoff 1.8, up to 3 trades a day and 30 days:

| | Chance of passing (20,000 simulated evaluations) |
|---|---|
| Best fixed risk (0.75 % on every trade) | 52.5 % |
| Risk policy | 71.2 % (the dynamic programme says 71.7 %) |
| Difference | +18.7 points, 95 % interval 17.7 to 19.6 |

The policy was solved for that edge. If the real win rate is 5 points lower, it still passes 39.0 % of the time against 21.1 % for the best fixed risk. The page shows that table for every input.

Two checks in the tests are worth mentioning. A fixed risk solved by the dynamic programme matches the evaluation simulator. And in a fair coin-flip game with a 5 % target and floor and bets of 0.5 % or 1 %, the best policy passes 52.4 %, not 50 %: losing past the floor costs nothing extra, so it pays to bet big near the floor and small near the target. That is the optional-stopping bound (5.5 / 10.5), and the solver finds it exactly.

**When you only estimate your edge.** A trader knows their edge only from their own trades, so the policy is solved from an estimate. The robustness study draws 30, 60 or 120 trades from a true edge, solves the policy and picks the best fixed risk from those trades alone, then scores both on the true edge (20 histories per cell, Signature rules, payoff 1.8):

| True win rate | Trades known | Policy | Best fixed risk | Gain |
|---|---|---|---|---|
| 40 % | 30 | 55.7 % | 32.4 % | +23.3 pts |
| 42 % | 30 | 69.5 % | 46.8 % | +22.7 pts |
| 45 % | 60 | 84.2 % | 68.8 % | +15.4 pts |
| 48 % | 120 | 94.7 % | 85.9 % | +8.8 pts |

The policy was never more than 1 point behind in any of the 240 histories. Knowing the true edge would add at most 4.5 points. Only the win rate is uncertain in this study; the full table is on the Risk policy page and in `backend/src/nexus/risk/data/policy_robustness.json`, and `nexus policy-robustness` reruns it.

![Risk policy](docs/screenshots/policy.jpg)

## Pass map

Each square is a win rate and a payoff (average win ÷ average loss). Its colour is the share of 800 simulated accounts that pass under the plan's rules, trading day by day with the daily-loss and drawdown checks after every trade. All squares use the same random draws, so neighbouring squares differ because of the edge and not because of noise.

Two lines are drawn on top: break-even after costs (dashed) and the line where the chance of passing reaches your target (solid). The gap between them is what the evaluation asks for beyond not losing money.

You can place yourself on the map by typing numbers, connecting an account, sending a bot from the bot tester, or pasting R-multiples. Your trades are resampled 400 times to show where the same trades could land with different luck.

Example: the EMA bot on 8 perpetuals with 4-hour bars, over its test period (571 trades, 33 % win rate, payoff 1.85), sits below break-even. At 0.25 % risk per trade it would need a 49.6 % win rate for even odds under the Signature rules.

![Pass map](docs/screenshots/pass-map.jpg)

## Bot tester

Entries fill at the next bar, a bar that touches both stop and target counts as a stop, and MyFundedPerps commission and hourly swap are charged on every trade. Parameters are chosen on the first 60 % of the history and judged only on the remaining 40 %. The verdict uses a deflated Sharpe ratio that accounts for how many combinations were tried.

On 8 Binance perpetuals from 2023 to 2026 on 4-hour bars, all three built-in strategies looked profitable in training and lost money out of sample. The screenshot shows the EMA bot on 12 perpetuals: +0.129 R per trade in training, −0.064 R in the test period.

![Bot tester](docs/screenshots/bot-tester.jpg)

## MyFundedPerps account

Paste an API key on the Desk, Breach risk or Account & rules page. A read-only key is enough, and `fp_test_` keys reach sandbox accounts. The page sends the key once; the server keeps it in memory (never on disk or in logs) and the browser holds only an expiring connection token. Requests are paced below MyFundedPerps' per-key limits (30 `GET`s a minute on sandbox, 60 on live), and errors keep the API's request id. [docs/myfundedperps-api.md](docs/myfundedperps-api.md) maps every rule of the developer guide to the code and its test. The MyFundedPerps developer API is in beta, so its responses can change. A self-hosted server can set `NEXUS_MFP_API_KEY` instead; that key is only used for administrators and never for publishing a Trader card.

The plan profiles (Select, Prime, Signature, Elite with a 3 % daily limit, Elite without) follow the firm's [rules documentation](https://docs.myfundedperpetuals.com/guides/challenges-and-rules.md) as of 2026-11-28. Rules read from the account take precedence.

With 20 trades or more, the history page simulates the evaluation from your own results. A sandbox Trader card says "Sandbox, simulated balance" on its face, and the account number is masked unless you choose to show it. A published card stores only the card, never the key or the fills, and can be deleted at any time.

![Account](docs/screenshots/account.jpg)

The card below was built from the sandbox account traded by the demo bot in `bots/` (17 trades rebuilt from its real fills, 2026-11-25 to 2026-11-29). The bot loses money after commissions, and the card says so: 24 % win rate, payoff 1.25, a simulated 0 % chance of passing, and an edge that is not yet proven either way.

![Trader card](docs/screenshots/trader-card.jpg)

## Market data

| Source | What | Check |
|---|---|---|
| Binance USD-M public archive | Hourly OHLCV and funding; 1-minute archives for the calibration study | Each monthly archive verified against its published SHA-256 |
| Hyperliquid `info` API | Candles, funding, public accounts by address | No keys |
| CSV upload | Your own OHLCV or trade statements | Timestamps, OHLC consistency and gaps validated |
| Synthetic generator | 8 assets, 2021–2025, hourly | Known ground truth, used to score detectors |

Synthetic series are marked as such wherever they appear and are never mixed with real data in one analysis.

![Volatility and regimes](docs/screenshots/volatility.jpg)

## Running it

With Docker:

```bash
docker compose up -d --build
docker compose --profile demo run --rm seed       # synthetic data + real Binance archives; prints demo logins
open http://localhost:3000                        # API reference at http://localhost:8000/api/v1/docs
```

`docker-compose.yml` is meant for local use. Read [SECURITY.md](SECURITY.md) before exposing it. For a server with HTTPS:

```bash
git clone https://github.com/ikermorote1-dev/Pajoru.git && cd Pajoru
cp .env.example .env            # NEXUS_DOMAIN, NEXUS_SECRET_KEY (openssl rand -hex 32), NEXUS_DB_PASSWORD
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile demo run --rm seed
```

Caddy gets the certificate. Only ports 80 and 443 are open.

Free hosting on a Hugging Face Space: create a Space with the Docker SDK and the free CPU hardware, add [`infra/spaces/Dockerfile`](infra/spaces/Dockerfile) to it as `Dockerfile`, and wait for the build (about 15 minutes). It downloads the code, loads real Binance data and serves Pajoru at `https://<user>-<space>.hf.space`. No accounts are created on it; visitors use it signed out.

Without Docker (Python 3.13, Node 22):

```bash
cd backend && python3.13 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
nexus demo                       # add --real to download Binance archives
NEXUS_PUBLIC_READ=true nexus serve --port 8000

cd frontend && npm ci && npm run dev     # http://localhost:3000, proxies /api to :8000
```

PostgreSQL/TimescaleDB and Redis are optional. Without them it runs on SQLite with in-process rate limits.

## API

Everything the pages do is available over REST (OpenAPI 3.1 at `/api/v1/docs`), with Python and TypeScript clients in `sdk/`.

```python
from nexus_sdk import NexusClient

nx = NexusClient("http://localhost:8000", api_key="nxk_…")
btc = nx.find_series("BTCUSDT")
print(nx.garch(btc["id"]).value["persistence"])
```

Long jobs return an id you poll at `GET /api/v1/jobs/{id}`; the clients wait for you. The internal package is still called `nexus`, the project's original name.

The Investigator page works offline by default with a deterministic writer. Setting `NEXUS_LLM_PROVIDERS='["anthropic","offline"]'` and `NEXUS_ANTHROPIC_API_KEY` lets Claude write the reports instead; every claim is still checked against the cited data, and a monthly budget (`NEXUS_LLM_MONTHLY_BUDGET_USD`) caps spending.

## Tests

CI runs lint, type checks, about 360 backend and SDK tests (on SQLite, and on TimescaleDB with Redis), frontend unit tests, Playwright flows and Docker builds. [TESTING.md](TESTING.md) lists what ran and what hasn't been tested.

Submission summary: [docs/submission.md](docs/submission.md) · More: [ARCHITECTURE.md](ARCHITECTURE.md) · [DECISIONS.md](DECISIONS.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

## License

[Apache 2.0](LICENSE). Third-party notices in [NOTICE](NOTICE).
