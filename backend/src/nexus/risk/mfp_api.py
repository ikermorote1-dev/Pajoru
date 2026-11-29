"""Read-only connection to the official MyFundedPerps REST API (docs.myfundedperpetuals.com).

Follows the developer guide (Authentication, Sandbox, Errors and Rate Limits, Pagination):

* GET only: Pajoru never places, modifies or closes orders here. A Read Only key is enough.
* The key goes in the ``Authorization: Bearer`` header, never in a URL, and is never logged. ``fp_test_``
  keys are sent only to the sandbox host and ``fp_live_`` keys only to the live host.
* Per-key ``GET`` budgets (30 a minute on sandbox, 60 on live, per the guide) are paced in this process
  below the published limit, shared by every request that uses the same key. Public endpoints (the market
  catalogue) are called without the key, so they never use the key's budget.
* ``429``, ``500`` and ``503`` are retried with exponential backoff and jitter, waiting at least
  ``Retry-After``; a long ``Retry-After`` is reported instead of blocking the request.
* ``X-RateLimit-Warning`` (sent while the per-key limits are in warning mode) is kept per key and shown.
* Errors keep the API's ``code`` and ``request_id``.
* The account's effective rules come from ``GET /v1/accounts/{id}/trading-policy`` (``account_rules``),
  with the account's ``requirements`` as fallback; a zero percentage disables a rule.

The developer API is in beta: breaking changes may be introduced at any time.
"""

from __future__ import annotations

import functools
import hashlib
import random
import threading
import time
from collections import deque
from typing import Any
from urllib.parse import quote

import httpx

from nexus.core.errors import ProviderError, ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.risk.rules import RuleParams

SANDBOX_URL = "https://sandbox.myfundedperpetuals.com"
LIVE_URL = "https://developers.myfundedperpetuals.com"
CRYPTO_COMMISSION_PER_FILL = 0.0003  # official: 0.03 % of notional per fill
CRYPTO_SWAP_PER_DAY = 0.0003  # official: 0.03 % of notional per day, charged hourly
NY = "America/New_York"
POSITION_FIELDS = ("symbol", "side", "size", "entry_price", "leverage", "realized_pnl", "fees", "funding")
BETA_NOTICE = "The MyFundedPerps developer API is in beta: breaking changes may be introduced at any time."

# Errors and Rate Limits → "Per-key GET limits": live 60 GET/min, sandbox 30 GET/min per key.
GET_LIMIT_PER_MIN = {"live": 60, "sandbox": 30}
BUDGET_SHARE = 0.8  # "pace requests below the limit rather than probing for it": leave room for the trader's tools
MAX_WAIT_S = 8.0  # longest pause inside one request; a longer wait is reported to the caller
MAX_RETRIES = 3


_JITTER = random.Random()  # noqa: S311 - jitter for retries, not security


class RateBudgetExhausted(ProviderError):
    code = "mfp_rate_budget"
    http_status = 429


class _KeyBudget:
    """Sliding one-minute window of GET requests for one key, shared by every client in this process."""

    def __init__(self, per_min: int) -> None:
        self.cap = max(1, int(per_min * BUDGET_SHARE))
        self.sent: deque[float] = deque()
        self.lock = threading.Lock()
        self.warning: str | None = None
        self.warning_at: float | None = None

    def wait_time(self, now: float) -> float:
        while self.sent and now - self.sent[0] >= 60.0:
            self.sent.popleft()
        return 0.0 if len(self.sent) < self.cap else 60.0 - (now - self.sent[0])

    def acquire(self, max_wait_s: float) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                wait = self.wait_time(now)
                if wait <= 0:
                    self.sent.append(now)
                    return
            if wait > max_wait_s:
                raise RateBudgetExhausted(
                    f"Pajoru paces this key below MyFundedPerps' limit of {int(self.cap / BUDGET_SHARE)} GET "
                    f"requests a minute; the next read is possible in {int(wait) + 1} s.",
                    details={"retry_after_s": int(wait) + 1},
                )
            time.sleep(wait + _JITTER.uniform(0, 0.25))


_BUDGETS: dict[str, _KeyBudget] = {}
_BUDGETS_LOCK = threading.Lock()


def _budget(api_key: str, environment: str) -> _KeyBudget:
    kid = hashlib.sha256(api_key.encode()).hexdigest()
    with _BUDGETS_LOCK:
        if kid not in _BUDGETS:
            _BUDGETS[kid] = _KeyBudget(GET_LIMIT_PER_MIN[environment])
        return _BUDGETS[kid]


def rate_warning(api_key: str) -> dict[str, Any] | None:
    """The last ``X-RateLimit-Warning`` MyFundedPerps sent for this key in the past 10 minutes, if any."""
    kid = hashlib.sha256(api_key.strip().encode()).hexdigest()
    with _BUDGETS_LOCK:
        b = _BUDGETS.get(kid)
    if b is None or b.warning is None or b.warning_at is None or time.monotonic() - b.warning_at > 600:
        return None
    return {"warning": b.warning, "seconds_ago": round(time.monotonic() - b.warning_at)}


def reset_budgets() -> None:
    with _BUDGETS_LOCK:
        _BUDGETS.clear()


# Demo mode: a recording of real sandbox responses, served by the same client so every page works without a
# key. It is labelled as recorded wherever it is shown, never sent to MyFundedPerps and never published.
DEMO_KEY = "fp_demo_recorded_sandbox"


@functools.cache
def demo_recording() -> dict[str, Any]:
    import json
    from pathlib import Path

    return dict(json.loads((Path(__file__).parent / "data" / "demo_account.json").read_text()))


def is_demo(api_key: str) -> bool:
    return api_key.strip() in (DEMO_KEY, "demo")


def _demo_handler(request: httpx.Request) -> httpx.Response:
    rec = demo_recording()
    path = request.url.path
    acc = rec["account"]
    if path == "/v1/accounts":
        return httpx.Response(200, json={"data": rec["accounts"]})
    if path == f"/v1/accounts/{acc['id']}/trading-policy":
        return httpx.Response(200, json={"data": rec["policy"]})
    if path == f"/v1/accounts/{acc['id']}":
        return httpx.Response(200, json={"data": acc})
    if path == "/v1/positions":
        return httpx.Response(200, json={"data": rec["positions"]})
    if path == "/v1/orders":
        return httpx.Response(200, json={"data": rec["orders_working"], "has_more": False, "next_cursor": None})
    if path == "/v1/fills":
        return httpx.Response(200, json={"data": rec["fills"], "has_more": False, "next_cursor": None})
    if path == "/v1/markets":
        return httpx.Response(200, json={"data": rec["markets"]})
    if path == "/v1/account-summary":
        return httpx.Response(
            200,
            json={
                "data": {
                    "account_count": len(rec["accounts"]),
                    "costs": acc.get("costs"),
                    "payouts_received": acc.get("payouts_received"),
                }
            },
        )
    if path.startswith("/v1/markets/") and path.endswith("/quote"):
        from urllib.parse import unquote

        market_id = unquote(path[len("/v1/markets/") : -len("/quote")])
        if market_id in rec["quotes"]:
            return httpx.Response(200, json={"data": rec["quotes"][market_id]})
    return httpx.Response(404, json={"error": {"code": "not_recorded", "message": "not in the demo recording"}})


def environment_for(api_key: str) -> tuple[str, str]:
    key = api_key.strip()
    if is_demo(key):
        return "sandbox", SANDBOX_URL
    if key.startswith("fp_test_"):
        return "sandbox", SANDBOX_URL
    if key.startswith("fp_live_"):
        return "live", LIVE_URL
    raise ValidationFailed("a MyFundedPerps API key starts with fp_test_ (sandbox) or fp_live_ (live)")


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers["Retry-After"])
    except (KeyError, ValueError):
        return None


def _explain(resp: httpx.Response, path: str, environment: str) -> ProviderError:
    """A ProviderError carrying the API's code, message and request_id (Errors and Rate Limits)."""
    body: dict[str, Any] = {}
    try:
        body = dict(resp.json().get("error") or {})
    except Exception:
        body = {}
    code = body.get("code")
    request_id = body.get("request_id") or resp.headers.get("X-Request-Id")
    details = {"status": resp.status_code, "code": code, "request_id": request_id}
    host = "sandbox" if environment == "sandbox" else "live"
    if resp.status_code == 401:
        msg = body.get("message") or "the API key is missing, invalid, revoked or for the other environment"
        return ProviderError(f"MyFundedPerps rejected the key ({host} host): {msg}", details=details)
    if resp.status_code == 403 and code == "sandbox_access_expired":
        return ProviderError(
            "Sandbox access has lapsed: it needs a challenge purchase in the last 90 days.", details=details
        )
    if resp.status_code == 403 and code == "insufficient_scope":
        return ProviderError(
            "This key cannot read that endpoint: affiliate keys read only /v1/affiliate.", details=details
        )
    if resp.status_code == 404:
        return ProviderError(
            "Not found for this key: the account is outside the key's account boundary, archived or not yours.",
            details=details,
        )
    if resp.status_code == 429:
        wait = _retry_after(resp)
        scope = resp.headers.get("X-RateLimit-Scope")
        return RateBudgetExhausted(
            f"MyFundedPerps rate limit reached{f' ({scope})' if scope else ''}"
            f"{f'; retry in {int(wait)} s' if wait else ''}.",
            details={**details, "retry_after_s": wait, "scope": scope},
        )
    return ProviderError(
        f"MyFundedPerps {path.split('?', maxsplit=1)[0]} returned HTTP {resp.status_code}"
        f"{f' ({code})' if code else ''}",
        details=details,
    )


class MfpClient:
    """GET-only client. ``http`` is injectable for tests."""

    def __init__(self, api_key: str, http: HttpClient | None = None, *, max_wait_s: float = MAX_WAIT_S) -> None:
        key = DEMO_KEY if is_demo(api_key) else api_key.strip()
        self.demo = key == DEMO_KEY
        self.environment, self.base = environment_for(key)
        self._auth = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        self._budget = _budget(key, self.environment)
        self.key_id = hashlib.sha256(key.encode()).hexdigest()  # identifies the key in caches, never the key
        self.max_wait_s = max_wait_s
        # retries are handled here (Retry-After, jitter), not by the generic client
        if self.demo and http is None:
            http = HttpClient(transport=httpx.MockTransport(_demo_handler), retries=0)
        self.http = http or HttpClient(timeout_s=20, retries=0)
        self.recorded_at: int | None = int(demo_recording()["recorded_at"]) if self.demo else None

    def _send(self, path: str, *, public: bool = False) -> httpx.Response:
        headers = {"Accept": "application/json"} if public else self._auth
        delay = 0.5
        for attempt in range(MAX_RETRIES + 1):
            if not public and not self.demo:
                self._budget.acquire(self.max_wait_s)
            try:
                resp = self.http.send_once("GET", self.base + path, headers=headers)
            except ProviderError:
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(delay + _JITTER.uniform(0, delay))
                delay *= 2
                continue
            warning = resp.headers.get("X-RateLimit-Warning")
            if warning and not public:
                with self._budget.lock:
                    self._budget.warning, self._budget.warning_at = warning, time.monotonic()
            if resp.status_code in (429, 500, 503) and attempt < MAX_RETRIES:
                wait = max(_retry_after(resp) or 0.0, delay)
                if wait > self.max_wait_s:
                    break
                time.sleep(wait + _JITTER.uniform(0, delay))
                delay *= 2
                continue
            return resp
        return resp

    def _get(self, path: str) -> Any:
        resp = self._send(path)
        if resp.status_code != 200:
            raise _explain(resp, path, self.environment)
        return resp.json().get("data")

    def get_page(self, path: str) -> dict[str, Any]:
        """A paginated list: the whole body (data, has_more, next_cursor)."""
        resp = self._send(path)
        if resp.status_code != 200:
            raise _explain(resp, path, self.environment)
        return dict(resp.json())

    def markets(self) -> list[dict[str, Any]]:
        """The tradable-market catalogue: a public endpoint, called without the key (no per-key budget)."""
        resp = self._send("/v1/markets", public=True)
        if resp.status_code != 200:
            raise _explain(resp, "/v1/markets", self.environment)
        return list(resp.json().get("data") or [])

    def accounts(self) -> list[dict[str, Any]]:
        return list(self._get("/v1/accounts") or [])

    def account(self, account_id: str) -> dict[str, Any]:
        return dict(self._get(f"/v1/accounts/{quote(str(account_id), safe='')}"))

    def policy(self, account_id: str) -> dict[str, Any]:
        return dict(self._get(f"/v1/accounts/{quote(str(account_id), safe='')}/trading-policy"))

    def account_summary(self) -> dict[str, Any]:
        """What every account the key reaches cost and paid out (GET /v1/account-summary)."""
        return dict(self._get("/v1/account-summary") or {})

    def positions(self, account_id: str) -> list[dict[str, Any]]:
        return list(self._get(f"/v1/positions?account_id={quote(str(account_id), safe='')}") or [])

    def rate_warning(self) -> dict[str, Any] | None:
        with self._budget.lock:
            if self._budget.warning is None or self._budget.warning_at is None:
                return None
            age = time.monotonic() - self._budget.warning_at
        return None if age > 600 else {"warning": self._budget.warning, "seconds_ago": round(age)}

    def close(self) -> None:
        self.http.close()


def _error_code(resp: Any) -> str | None:
    try:
        return str(resp.json()["error"]["code"])
    except Exception:
        return None


def rules_to_params(account: dict[str, Any], policy: dict[str, Any]) -> RuleParams:
    """The account's own rules as RuleParams.

    The trading policy's ``account_rules`` are the effective rules (Account trading policy: "use returned
    values instead of copying plan numbers"); the risk snapshot's ``requirements`` fill any gap. Percentages
    are whole numbers (4 = 4 %) and a zero percentage disables that rule. The daily loss resets at
    midnight New York (Challenges and Rules).
    """
    req = (account.get("risk") or {}).get("requirements") or {}
    rules = {r["id"]: r.get("parameters") or {} for r in policy.get("account_rules", []) if "id" in r}

    def pct(rule_id: str, req_key: str) -> float | None:
        value = rules.get(rule_id, {}).get("pct")
        if value is None:
            value = req.get(req_key)
        try:
            v = float(value) if value is not None else 0.0
        except (TypeError, ValueError):
            v = 0.0
        return v / 100 if v > 0 else None

    dd_pct = pct("max-drawdown", "max_drawdown_pct")
    if dd_pct is None:
        raise ValidationFailed("this account reports no drawdown rule; Pajoru's simulations need one")
    dd_type = str(rules.get("max-drawdown", {}).get("type", "static"))
    consistency = pct("consistency", "consistency_pct")
    fee_exempt = bool(policy.get("fee_exempt"))
    return RuleParams(
        account_size=float(account["starting_balance"]),
        profit_target_pct=pct("profit-target", "profit_target_pct"),
        max_drawdown_pct=dd_pct,
        drawdown_type="static" if dd_type == "static" else "trailing_intraday",
        daily_loss_pct=pct("max-daily-loss", "daily_loss_pct"),
        daily_reset_timezone=NY,
        daily_reset_hour=0,
        min_trading_days=int(req.get("minimum_trading_days") or 0),
        time_limit_days=None,
        consistency_max_day_share=consistency,
        commission_rate_per_fill=0.0 if fee_exempt else CRYPTO_COMMISSION_PER_FILL,
        swap_rate_per_day=0.0 if fee_exempt else CRYPTO_SWAP_PER_DAY,
    )


def account_view(account: dict[str, Any], policy: dict[str, Any], positions: list[dict[str, Any]]) -> dict[str, Any]:
    """Everything the UI shows for one account, with limits in currency and the share already used."""
    risk = account["risk"]
    params = rules_to_params(account, policy)
    start = float(account["starting_balance"])
    daily_limit = params.daily_loss_pct * start if params.daily_loss_pct else None
    dd_limit = params.max_drawdown_pct * start
    room = risk.get("daily_loss_room")
    dd_room = risk.get("max_drawdown_room")
    limits = policy.get("limits", {})
    return {
        "id": account["id"],
        "account_number": account.get("account_number"),
        "name": account.get("display_name") or account.get("name"),
        "stage": account.get("stage"),
        "status": account.get("status"),
        "starting_balance": start,
        "balance": account.get("balance"),
        "equity": risk.get("equity"),
        "unrealized_pnl": risk.get("unrealized_pnl"),
        "marks_complete": risk.get("marks_complete"),
        "observed_at": risk.get("observed_at"),
        "daily_loss": {
            "limit": daily_limit,
            "floor": risk.get("daily_loss_floor"),
            "room": room,
            "used_share": (1 - room / daily_limit) if daily_limit and room is not None else None,
        },
        "max_drawdown": {
            "limit": dd_limit,
            "floor": risk.get("max_drawdown_floor"),
            "room": dd_room,
            "used_share": (1 - dd_room / dd_limit) if dd_room is not None else None,
        },
        "profit": {
            "target": params.profit_target_pct * start if params.profit_target_pct else None,
            "remaining": risk.get("remaining_profit_equity"),
        },
        "rules": params.model_dump(),
        "policy": {
            "manual_trading_blocked": policy.get("manual_trading_blocked"),
            "opening_exposure_restricted": policy.get("opening_exposure_restricted"),
            "payout_pending": policy.get("payout_pending"),
            "max_open_positions": limits.get("max_open_positions"),
            "trades_per_minute": limits.get("trades_per_minute"),
            "min_order_notional_usd": limits.get("min_order_notional_usd"),
        },
        "open_positions": [
            {
                k: p.get(k)
                for k in ("symbol", "side", "size", "entry_price", "leverage", "realized_pnl", "fees", "funding")
            }
            for p in positions
        ],
    }


def snapshot(api_key: str, http: HttpClient | None = None) -> dict[str, Any]:
    client = MfpClient(api_key, http)
    try:
        listed = client.accounts()
        accounts = [a for a in listed if a.get("status") == "active"] or listed
        views = []
        for a in accounts[:5]:  # 3 GETs per account: stay well inside the per-key GET budget
            full = client.account(a["id"])
            views.append(account_view(full, client.policy(a["id"]), client.positions(a["id"])))
        return {"environment": client.environment, "accounts": views}
    finally:
        client.close()
