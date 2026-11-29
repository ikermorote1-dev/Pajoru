# How Pajoru uses the MyFundedPerps API

Checked against the developer guide at docs.myfundedperpetuals.com on 2026-11-29: Authentication, Sandbox and test keys, Errors and Rate Limits, Pagination, Idempotency, Account trading policy, Account streaming, Market data streaming, Trading with the API, API capabilities, API Key Settings and Quickstart. The developer API is in beta, and breaking changes may be introduced at any time.

## The web app (read-only)

| Guide rule | What Pajoru does | Where | Test |
|---|---|---|---|
| Send the key as `Authorization: Bearer`, never in a URL or logs | Header only; errors and responses never contain the key | `risk/mfp_api.py` | `test_api_mfp_connect.py`, `test_risk.py` |
| Keep keys server-side, never in browser code | The page sends the key once to `POST /risk/mfp/connect`; the server keeps it in memory and returns an expiring `mfpc_…` token, the only thing the browser sends afterwards | `risk/mfp_connections.py`, `frontend/src/lib/mfp.ts` | `test_api_mfp_connect.py` |
| `fp_test_` keys only on `sandbox.…`, `fp_live_` only on `developers.…` | The host is chosen from the key prefix | `environment_for` | `test_risk.py` |
| Read Only is enough for reads | Only `GET` requests are sent | `MfpClient` | every MyFundedPerps API test checks the methods |
| Per-key `GET` limits: 30/min sandbox, 60/min live | Every request with the same key shares one pacing window at 80 % of the limit; past it, a long wait is reported instead of probing | `_KeyBudget` | `test_mfp_guide.py` |
| Public endpoints need no key | The market catalogue is read without the key, so it costs nothing from the key's budget | `MfpClient.markets` | `test_mfp_guide.py` |
| `429`, `500`, `503`: exponential backoff with jitter, respect `Retry-After` | Retried up to 3 times, never sooner than `Retry-After`; a longer wait is returned to the page with the seconds to wait | `MfpClient._send` | `test_mfp_guide.py` |
| `X-RateLimit-Warning` during the grace period | Kept per key and shown on the Desk and Breach risk pages | `rate_warning` | `test_mfp_guide.py` |
| Keep `request_id`; handle `sandbox_access_expired`, `insufficient_scope`, wrong host | Each error keeps the API's code and request id with a plain explanation | `_explain` | `test_mfp_guide.py` |
| Use the account stream instead of polling | Breach risk opens the account stream and re-reads only when it reports a change; without it, positions and orders are read every 20 s (about 9 `GET`s a minute per account) | `risk/copilot.py` | |
| Stream: Bearer on upgrade, snapshot then events, resume with `resume`, `last_seq`, `since`, 45 s silence | As written | `risk/mfp_stream.py` | `test_mfp_stream.py` |
| Stream close codes: `1012` now, `4008` fresh snapshot, `1011`/`4013` backoff with jitter, `4001` stop | As written; an upgrade refused with `429` waits for `Retry-After` | `AccountStream._closed_for_good` | `test_mfp_stream.py` |
| Deduplicate replayed events by `id` | Fills and alert fires by id; other events when flagged `replay` | `AccountStream.handle` | `test_mfp_stream.py` |
| One socket per key | Every session that uses a key shares one stream | `shared_stream` | `test_mfp_stream.py` |
| Use the returned rules, not plan numbers; a zero percentage disables a rule | Rules come from the trading policy's `account_rules`, with the risk snapshot's `requirements` as fallback | `rules_to_params` | `test_mfp_guide.py` |
| Fetch the policy when selecting an account, do not poll it | Read once per account load | `mfp_history.load_account` | |
| Opaque cursors, URL-encoded, not reused across endpoints | Fills are paged with their own cursor; paging stops at the key's budget and keeps the newest fills, marked as truncated | `fetch_fills` | `test_mfp_guide.py` |
| Avoid repeated reads | One account load (account, policy, fills) is shared for 30 s by the history, pass map, trader card and risk policy | `load_account` | `test_mfp_guide.py` |
| Track the pass with equity, not realized balance | The pass is reached when equity, including open P&L, reaches the target | simulators | |

## The sandbox bot (`bots/mfp_bot.py`, trades)

| Guide rule | What the bot does | Test |
|---|---|---|
| `Idempotency-Key` on every order, close and bulk action; reuse it when retrying | One key per operation, kept across every retry | `test_mfp_bot_guide.py` |
| If a placement response is lost, find the order by `client_order_id` | `place_order` looks it up before giving up | `test_mfp_bot_guide.py` |
| `expected_price` is the quote's `mid` | As written; sizing uses `estimated_fill_price` | |
| An accepted order starts `pending`: read it until `filled` or `rejected`, with backoff | `await_order` | `test_mfp_bot_guide.py` |
| Bulk cancel and close return `202`: repeat with the same key until `completed`; `409 operation_in_progress` means wait | `bulk` | `test_mfp_bot_guide.py` |
| `422` is a trading-rule rejection, not a retry | Logged with code and request id, the market is skipped for the day, the policy is re-read | `test_mfp_bot_guide.py` |
| Read the policy when starting and after a rejection, not every second | Every 10 minutes and after any rejection | |
| Respect the `GET` budget | About 9 `GET`s a minute while running; market quotes at start-up are spaced 2.1 s apart | |

## Not used, and why

- **Market data stream.** From 1 December 2026 it requires a live (`fp_live_`) key and refuses sandbox keys. Pajoru's prices come from public venue feeds, and MyFundedPerps quotes are read only to check that each market maps to the right public feed (cached for 20 s).
- **MCP server and CLI.** They are for assistants and terminals; Pajoru calls the REST API directly, as the guide recommends for applications.
- **Partner key.** Pajoru is not a registered partner. On a shared server every trader's key keeps its own budget, and all of them share the server's per-IP allowance of about 300 requests a minute.
