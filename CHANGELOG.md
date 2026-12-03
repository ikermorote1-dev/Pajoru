# Changelog

Versions follow SemVer. The HTTP API is versioned separately under `/api/v1`; the OpenAPI contract test fails on breaking changes.

## 0.18.1 (2026-12-03)

- The pre-trade gate answers in about 10 s on a 0.1-CPU free instance instead of timing out: it takes the policy's advice from one solve (`sizing.advise_now`, tested to give the same risk as the full policy) and searches the largest safe size only when the order is over the limit. The web proxy waits up to 120 s.
- The single-container image builds from the repository's own files when they are in the build context (Render), so a cached clone can no longer serve old code.

## 0.18.0 (2026-12-02)

- Pre-trade gate (`POST /api/v1/risk/gate`): one verdict for an order before it is sent, GO, RESIZE or BLOCK, from six checks (stop attached, room left today, edge after costs, the policy's skip, the breach chance with the order against the trader's limit, the size against the policy), each with its numbers and the suggested size. `mode: "limits"` keeps the stop, room and breach checks. On a losing edge the policy's maximum bet is never used to size.
- On the Desk: a gate panel under the readings.
- MCP server (`sdk/mcp/pajoru_mcp.py`): `check_order`, `account_today`, `find_market` and `trade_replay` for AI agents, with instructions to check every order first. Works with mcp 1.x and 2.x; tested end to end with an in-memory MCP client.
- Sandbox bot: `--gate URL` checks every entry first, resizes on RESIZE, skips on BLOCK and fails closed.
- Demo mode: orders can be tested on Breach risk and the gate (markets map to the live public price feed; the recording has no MyFundedPerps quotes).

## 0.17.0 (2026-12-01)

- Discipline checks on Account & rules, from the account's own fills: trades opened within 30 minutes of a losing trade against every other trade, the median risk on the trade after a loss against the trade after a win, and the longest losing and winning runs. A comparison needs 5 trades on each side; with fewer it says so.
- Trade replay: where the dollar difference comes from (losses avoided and wins missed by stopping, smaller and larger sizes), your largest risk against Pajoru's, and a CSV download of every decision.
- Risk policy: a risk card, the policy in ten lines (what to risk on the first trade of a day by where the account stands, with the chance of passing), to copy as text or print on its own.
- Desk: the loss budget, how many full losses at the recommended size fit before the daily limit and the drawdown floor.
- Home: "Pajoru never", five things it never does, each linked to where it is checked, with the robustness study read live.

## 0.16.0 (2026-11-29)

- Trade replay (`/trade-replay`, `POST /api/v1/risk/policy/replay`): an account's own closed trades, in order and with the same result in R, at the risk the policy would have advised before each one, next to what actually happened under the same rules. Before each trade the policy knows only the trades closed by then (topped up to 20 with the assumed edge) and stops when that estimate loses money after costs, as the Desk advises. Shows both equity paths against the target and floors, where each ended, the dollar difference and every decision with its reason. Labelled hypothetical. On the demo account: −$1,437 actual, −$148 at the policy's size.
- The Desk links to the replay under its readings; the menu and home page list it.
- Percentages no longer print "-0.00%".
- The single-container image runs on a Render free web service (`$PORT`, app folder owned by the runtime user); the public instance is at https://pajoru.onrender.com. The Desk and Breach risk poll no faster than twice the last answer, so a 0.1-CPU instance keeps up.

## 0.15.0 (2026-11-29)

Instrument-panel look.

- Blue-black surfaces with hairlines and corner ticks on every panel, a faint reticle behind the page, one amber signal colour for actions and the live reading.
- Geist for text and Geist Mono for every figure (bundled with the `geist` package, no font requests at run time).
- Desk readings in large mono figures with a thin meter for each probability; the next-trade reading is framed in amber.
- Top bar: a live dot and the time left to the New York reset on every page. Sidebar: mono group labels and an amber marker on the current page.
- Home page leads with "Know what to risk before the next trade."
- Charts, the policy map and the Trader card use the new palette. axe-core: 0 WCAG 2.1 AA violations on 20 pages, contrast included.

## 0.14.0 (2026-11-29)

- The risk policy uses an account's own trades from the first one: with n < 20 closed trades, each weighs 1/20 and the assumed win rate and payoff fill the rest, so the estimate moves to the trader's record one trade at a time and reaches it at 20 without a jump. The response reports `assumed_trades` and the average R of the account's own trades.
- When the edge after costs is negative, the Desk says "stop: losing edge" instead of a size, with the loss per trade and the bet size passing would take. On a losing edge the policy's only route to the target is maximum bets; Pajoru shows that and does not recommend it.

## 0.13.0 (2026-11-29)

- Desk "today" strip: how much can still be lost today and against which limit, the chance of hitting it before the reset, the risk for the next trade in % and dollars, and the chance of passing from here. The risk policy is solved on its own when the Desk connects and again every 5 minutes; with fewer than 20 closed trades it uses a 42 % win rate and payoff 1.8 and says so next to the number.
- Risk policy: "Is another evaluation worth paying for?" turns the chance of passing into attempts and expected cost to get funded, for the policy and the best fixed risk, from the challenge price read from the account (editable). It warns when the edge after costs is negative, and shows what all the key's accounts have cost and paid out (`GET /v1/account-summary`).
- The menu and home page only list the tools for passing an evaluation and the bot tester. The research pages stay reachable by URL.

## 0.12.0 (2026-11-29)

- One MyFundedPerps connection for the whole app: paste a key once; the browser keeps only the server's token for the tab, shows the connected account in the top bar, and the Desk and Breach risk start on their own.
- Demo mode: **Try the demo** replays a real sandbox account recorded on 29 November 2026 through the same client, so every account page works without a key. It is labelled as recorded, never contacts MyFundedPerps and cannot be published.
- Risk policy robustness study (`nexus policy-robustness`, `GET /risk/policy/robustness`): with the edge estimated from 30 to 120 trades, the policy was never more than 1 point behind the best fixed risk chosen from the same trades in 240 histories, and ahead by 9 to 23 points on average. Shown on the Risk policy page.
- Focused menu: the evaluation tools first, the bot tester next, and the market research pages in a collapsed Lab group.
- Plain-language notes on the Desk panels that use R, t-statistics and the Kalman filter.

## 0.11.0 (2026-11-29)

- Desk account panels (`POST /risk/mfp/desk`), all from one shared, budget-paced read of the account's fills: P&L since the start and today, fill activity by market, side and hour over 24 hours, markets ranked by the t-statistic of their mean R (5 trades or more), recent fills classed as open, add, reduce, close or flip with their exit type, a local-level Kalman filter on R with the probability that the edge is positive, net long and short exposure through time, and the risk policy's chance of passing after each closed trade (from 20 trades).
- The Desk no longer prints "undefined" for the stops line when there are no positions.

## 0.10.0 (2026-11-29)

Aligned with the MyFundedPerps developer guide (read in full on 2026-11-29); `docs/myfundedperps-api.md` maps each rule to the code and its test.

- Keys stay on the server: a page sends the key once to `POST /risk/mfp/connect` and then uses an expiring `mfpc_…` token. `POST /risk/mfp/disconnect` forgets it.
- Per-key `GET` budgets (30 a minute on sandbox, 60 on live) are paced at 80 % across every request that uses the key; a longer wait is reported with the seconds to wait. The public market catalogue is read without the key.
- `429`, `500` and `503` are retried with exponential backoff and jitter, never sooner than `Retry-After`. Errors keep the API's code and `request_id` and explain `sandbox_access_expired`, `insufficient_scope`, wrong-host `401` and `404`.
- `X-RateLimit-Warning` is shown on the Desk and Breach risk pages.
- Account stream: `1012` reconnects at once, `4008` reconnects for a fresh snapshot, `1011` and `4013` back off with jitter, an upgrade refused with `429` waits for `Retry-After`, replayed events are applied once, and one socket is shared per key.
- Rules come from the trading policy's `account_rules` (a zero percentage disables a rule), with the risk snapshot's `requirements` as fallback.
- One account load is shared for 30 s by the history, pass map, trader card and risk policy; fill paging stops at the key's budget and keeps the newest fills.
- Sandbox bot: one `Idempotency-Key` per operation across retries, recovery by `client_order_id` when a response is lost, `expected_price` from the quote's `mid`, pending orders read until they settle, bulk cancel and close repeated until `completed`, and the trading policy read every 10 minutes and after a rejection.
- Space image: `nexus demo --no-users` and an option to allow framing by named hosts (`NEXUS_FRAME_ANCESTORS`).

## 0.9.0 (2026-11-29)

- Risk policy (`/policy`, `POST /api/v1/risk/policy`): the risk per trade that maximises the chance of passing, by dynamic programming over equity, start-of-day equity, trades left today and day. Works from a win rate and payoff, pasted R-multiples, or a MyFundedPerps account (its rules, its trades from 20 onwards, and today's position read from the daily floor).
- The policy is checked by simulation with exact equity and rules, compared with every fixed risk on the same random draws, and stress-tested with a weaker and stronger win rate.
- Review fixes before release: advice just above today's floor is read from a live state (it could say 3 %); trades already taken today are counted from the account; the evaluation's time limit caps the horizon and a consistency rule is flagged as not modelled; the gain's interval uses the paired paths; account numbers are masked unless asked; cost inputs stay editable for accounts with fewer than 20 trades.
- The solver shifts whole rows instead of gathering them and precomputes the daily-floor masks: the same request went from about 16 s to about 2 s with identical values. The largest allowed request (600 day-trade steps, 50,000 paths) takes about 7 s.
- The sidebar shows the plain "Pajoru" wordmark; the "P" mark is gone.
- Numbers use the system font with tabular figures instead of a monospace font.
- The Desk can size the next trade with the risk policy, from the account's own trades (20 or more) and today's position.

## 0.8.0 (2026-11-28)

New look and plainer wording across the app and the docs.

- Graphite and brass colours instead of navy and cyan, system fonts instead of bundled IBM Plex, no glows or shadows, 6 px corners.
- Pages are named after what they do: Desk, Breach risk, Account & rules, Pass map, Trader card, Bot tester, Backtests, Volatility & regimes, Correlations, Replay, Scenarios, Events, Investigator, Notes, Shared research, API, System status. URLs are unchanged.
- The sidebar is grouped into Your account, Strategies, Markets and Workspace, without numbered codes.
- Status labels are a coloured dot and a lowercase word. Headings and table headers are sentence case.
- The home page starts from three tasks instead of a list of systems.
- README rewritten; the planning documents moved to `docs/`. The 0.1.0 release notes and the project status page were folded into TESTING.md.
- The market picker no longer prints "synthetic" twice.
- Red text is lighter (#ea5f5f) to keep 4.5:1 contrast on panels, and links inside sentences are underlined. axe-core reports 0 WCAG 2.1 AA violations on all 19 pages.

## 0.7.2 (2026-11-28)

Fixes from a correctness review of 0.1 to 0.3, each with a regression test in `tests/unit/test_review_fixes.py` or `tests/api/test_api_mfp_keys.py`.

- Database writes are committed before the response goes out, so a 2xx can't hide a failed commit.
- A breach after the profit target no longer undoes a pass, and the pass waits for the minimum trading days.
- Bot tester: trades still open at the end are settled, a brief lack of room is no longer called stalled, grid sizes are checked, impossible parameters are refused.
- MyFundedPerps client: cursors, account ids and order queries are URL-encoded; a null balance falls back to the starting balance.
- LLM calls billed before failing count against the budget.
- An admin can't deactivate their own account. Built-in rule profiles are written once at start-up.
- Sandbox bot: keeps a drawdown reserve when there is no daily limit, pauses after five failures in a row, skips a market with a bad quote, counts margin already used in the same scan.

## 0.7.1 (2026-11-28)

Fixes from a correctness review of 0.4 to 0.7.

- Minutes to the New York reset were off by an hour on the two days the clocks change.
- The server's MyFundedPerps key is only used for administrators. Publishing a Trader card always needs the caller's own key.
- Short account numbers are masked too. The loss at the stop uses the same fill price as the simulation.
- Breach risk sessions are built outside the global lock, an explicit account id must belong to the key, idle sessions are closed by a background thread, and the account is re-read whenever the stream reports a change.
- A position with no public price feed no longer breaks the estimate: with a stop it is assumed to fill there, without one the probability is shown as a lower bound.
- The Trader card shows no chance of passing when the average loss is outside the simulated risk range.
- Pages no longer show the previous account after switching keys.
- `websockets` is declared as a dependency.

## 0.7.0 (2026-11-28)

- Desk (`/mission`): equity, room, breach risk, equity paths to the reset, positions with stop-or-target odds, a position and correlation diagram, refresh timings, calibration and account-stream events on one screen.
- The breach-risk response now includes refresh timings, the positions' correlation matrix and where the simulated paths end.
- A stop the price has already crossed is shown as crossed, not as missing.

## 0.6.0 (2026-11-28)

- Breach risk (`/copilot`): live chance that a MyFundedPerps account touches its loss floor before the daily reset. Filtered historical simulation on 1-minute returns with a Brownian-bridge correction, per-position contributions, alerts.
- What-if orders: the risk with an extra order, and the largest size under a chosen limit.
- Client for the MyFundedPerps account stream, with resume and backoff; falls back to re-reading every 20 s.
- Calibration study (`nexus calibrate-breach`): 2,000 out-of-sample situations, Brier score, ECE, AUC, slope, reliability table and three baselines. The report ships with the package.

## 0.5.0 (2026-11-28)

- Trader card (`/card`): a 1200 × 630 summary of a MyFundedPerps account built from its fills: chance of passing, edge with a bootstrap interval, closest approach to each floor, a small pass map, a SHA-256 of the fills.
- Published cards with a public link and a server-drawn preview image. The owner can delete them.
- PNG download and clipboard copy.
- Sandbox bot: `--until-closed-trades` and `--deadline-hours`.
- Migration `0002` adds the `trader_cards` table.

## 0.4.0 (2026-11-28)

- Pass map (`/pass-map`): chance of passing over win rate × payoff, with break-even and target lines, five layers, and your own position with a bootstrap cloud.
- The bot tester can send a bot's test-period trades to the pass map.

## 0.3.0 (2026-11-28)

- Bot tester (`/bot-lab`): EMA crossover, Donchian breakout and RSI reversion, with next-bar fills, commission and swap, a train/test split and a deflated Sharpe ratio.
- Trading history from the MyFundedPerps API: trades rebuilt from fills, results by market, side, hour and weekday, and evaluation odds from 20 trades.
- The simulator charges swap for the holding time.

## 0.2.0 (2026-11-28)

- Read-only MyFundedPerps account: equity, daily-loss room, drawdown room, profit still needed, the account's rules and positions.
- The project was renamed from Nexus to Pajoru.
- Plan profiles now follow the official rules: 0.03 % commission per fill on crypto, reset at midnight New York, Elite with a 3 % daily limit.

## 0.1.0 (2026-11-27)

First release: the analysis pages (volatility and regimes, correlations, replay, scenarios, investigator, risk, events, backtests, notes, API, system status, shared research), the FastAPI backend with Python and TypeScript clients, Docker images and CI.

Fixed before release: candle charts now keep true highs and lows, the correlation layout no longer collapses near-identical assets, TimescaleDB schema drift, concurrent migrations, the production placeholder secret, and the rate-limit cost of heavy anonymous requests.
