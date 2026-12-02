# Pajoru: Build of the Month submission

**Live app:** https://pajoru.onrender.com (free hosting: the first visit after a quiet spell can take about a minute)

**Repository:** https://github.com/ikermorote1-dev/Pajoru (Apache 2.0)

**Demo video (1:46, no sound):** https://github.com/ikermorote1-dev/Pajoru/blob/HEAD/docs/demo/pajoru-demo.mp4

## In one paragraph

Pajoru is a set of risk tools for traders on MyFundedPerps evaluation accounts. It reads the account through the official REST API, read-only (`GET` requests only, the key is never stored), and answers three questions that decide whether an evaluation passes: how likely am I to hit today's loss limit before the reset, how much should I risk on the next trade from where I stand, and what win rate and payoff do these rules actually require.

## See it in 60 seconds

1. Open https://pajoru.onrender.com and press **Try the demo** (no key needed: a real sandbox account recorded on 29 November 2026; prices stay live).
2. **Desk**: four numbers on top, without pressing anything: what you can still lose today, the chance of hitting it before the reset, what to risk on the next trade, and your chance of passing. Below: P&L, fill activity, markets ranked by your edge, and whether that edge is changing.
3. **Risk policy** → *My MyFundedPerps account* → **Solve**: what to risk on the next trade, the expected cost to get funded, and the study showing the policy still wins when the edge is only estimated.
4. **Trade replay**: the demo account's 17 real trades at the size Pajoru would have advised, knowing only what it knew then: −$148 instead of −$1,437, because the policy stopped once the trades so far lost money after costs.
5. **Pass map**: the win rate and payoff the rules demand, with the account placed on it.

With your own account, paste a read-only key once; the server holds it and every page uses the same connection.

## What is new

**Risk policy (`/policy`).** Most traders risk a fixed amount per trade. Pajoru treats the evaluation as a sequence of decisions and solves it by dynamic programming. The state is equity, equity at the start of the day, trades left today and the day; the actions are the risk levels from skipping the trade to 3 %. The result is the risk to take in every situation. The policy is then checked in a simulation with exact equity and the exact rules.

On the Signature rules ($100,000, 10 % target, 6 % static drawdown, 3 % daily limit), with a 42 % win rate, payoff 1.8, up to 3 trades a day and 30 days:

| | Chance of passing, 20,000 simulated evaluations |
|---|---|
| Best fixed risk (0.75 % per trade) | 52.5 % |
| Risk policy | 71.2 % |
| Difference | +18.7 points |

With a win rate 5 points lower than assumed, the policy still passes 39.0 % against 21.1 % for the best fixed risk. And because a trader only knows an estimate of their edge, a robustness study solves the policy from 30, 60 or 120 sampled trades and scores it on the true edge: across 240 histories it was never more than 1 point behind the best fixed risk chosen from the same trades, and ahead by +9 to +23 points on average. The solver reproduces the evaluation simulator for a fixed risk and finds the exact optional-stopping bound in a fair game (5.5 / 10.5 = 52.4 %, not 50 %). The Desk shows the recommended risk for the next trade in dollars as soon as an account is connected, from today's position and the account's own trades from the first one: below 20 trades the missing ones are filled with a stated edge (42 %, payoff 1.8), and each new trade replaces one of them. If the trades lose money after costs, the only way left to pass is maximum bets; the Desk says *stop: losing edge* and shows why, instead of recommending them. The demo account (17 trades, −0.30 R a trade after costs) shows exactly that.

**What it costs to get funded.** The same simulation prices the evaluation: in the example above, 71.2 % per attempt means 1.40 attempts on average against 1.90 with the best fixed risk, so the policy saves half a challenge fee per funded account; the page does this for the trader's own numbers and warns when the edge after costs is negative, in which case no sizing makes another attempt worth buying.

**Breach risk (`/copilot`, `/mission`).** This is the live probability that the account touches its loss floor before midnight New York. It is computed from the open positions, their stops and targets, and 1-minute returns: filtered historical simulation, 2,000 paths, and a Brownian-bridge correction for touches inside a minute. It was scored out of sample on 2,000 random situations over 18 months of 1-minute Binance data, from 108 archives verified by SHA-256:

| Model | Brier | AUC | Calibration slope |
|---|---|---|---|
| Pajoru | 0.119 | 0.891 | 0.99 |
| Gaussian, constant volatility | 0.124 | 0.881 | 1.01 |
| Rule of thumb (loss at stops vs room) | 0.542 | 0.628 | 1.60 |

When it said 25 %, the floor was touched 26 % of the time.

**Pre-trade gate (Desk, `POST /risk/gate`, MCP, bot).** One verdict before an order is sent: GO, RESIZE or BLOCK, from six checks with their numbers (stop, today's room, edge after costs, the policy, the breach chance with the order, the size against the policy). The same check is an MCP tool for AI agents (`sdk/mcp/pajoru_mcp.py`, with instructions to check every order first) and a `--gate` flag for the sandbox bot, which fails closed. Pajoru becomes the risk layer other tools call, not one more dashboard.

**Pass map (`/pass-map`).** This heatmap shows the chance of passing at every win rate and payoff, under the plan's rules. It marks the break-even line and the line the rules demand, and places your own trades on the map with a bootstrap cloud.

**Trader card (`/card`).** It summarises an account on one 1200 × 630 image built from its fills. The example below is the sandbox account traded by the demo bot (17 trades): it loses money after commissions, and the card shows a simulated 0 % chance of passing rather than a flattering number.

![Trader card](screenshots/trader-card.jpg)

**Also:** a bot tester (strategies tuned on 60 % of the data and judged on the 40 % they never saw, with MyFundedPerps fees and swap), trading history rebuilt from fills, and replay, scenario and correlation tools for market research.

## How it uses the MyFundedPerps API

- Endpoints: accounts, account, trading policy, fills, positions, orders, markets and quotes, all `GET`. The account stream (WebSocket) is used when reachable, with a REST fallback.
- The account's own rules (target, floors, daily limit, reset time) override the built-in profiles.
- Sandbox accounts are labelled as sandbox everywhere. Account numbers are masked unless the owner asks to show them.

## How to check it

```bash
git clone https://github.com/ikermorote1-dev/Pajoru.git && cd Pajoru
docker compose up -d --build && docker compose --profile demo run --rm seed
open http://localhost:3000
```

On every push CI runs lint, strict typing, the backend tests (417 pass locally; 17 more need PostgreSQL and Redis, which CI provides), frontend unit tests, 32 Playwright flows against the running app, and Docker builds. `TESTING.md` lists what each suite checks and what has not been tested. The calibration study can be rerun with `nexus calibrate-breach`.

## Limits, stated plainly

- Simulations are not forecasts. The risk policy is optimal for the edge you give it; the page shows what happens if the edge is weaker.
- The breach model was calibrated on crypto perpetuals: 103 of the 109 markets MyFundedPerps listed on 29 November 2026. The other 6 (AAPL, AMZN, MSFT, SP500, JP225, Brent) use the same model without a calibration study.
- The risk policy models every rule of the MyFundedPerps evaluations: static drawdown, daily loss from start-of-day equity, no minimum days, no time limit, no consistency rule (official documentation). Trailing drawdowns and minimum days, used by other firms, are refused with a message; a consistency rule is flagged as not modelled.
- The public instance runs on a free plan (0.1 CPU, 512 MB): the risk policy takes about 10 s there instead of 1 s.
