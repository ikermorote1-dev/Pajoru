"""The MyFundedPerps client follows the developer guide: budgets, retries, errors, rules, pagination."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from nexus.core.errors import ProviderError, ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.risk import mfp_api, mfp_history
from nexus.risk.mfp_api import MfpClient, RateBudgetExhausted, rules_to_params


def client(handler: Any, key: str = "fp_test_guide", **kw: Any) -> MfpClient:
    return MfpClient(key, HttpClient(transport=httpx.MockTransport(handler), retries=0), **kw)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(mfp_api.time, "sleep", slept.append)
    return slept


def test_sandbox_key_is_paced_below_30_gets_a_minute() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    c = client(handler, max_wait_s=0)
    sent = 0
    with pytest.raises(RateBudgetExhausted) as err:
        for _ in range(40):
            c.accounts()
            sent += 1
    assert sent == 24 == len(calls)  # 80 % of the published 30 GET/min, then stop instead of probing
    assert err.value.details["retry_after_s"] > 0
    # another client with the same key shares the budget; a live key has its own, larger one
    with pytest.raises(RateBudgetExhausted):
        client(handler, max_wait_s=0).accounts()
    live = client(handler, key="fp_live_guide", max_wait_s=0)
    for _ in range(48):
        live.accounts()
    with pytest.raises(RateBudgetExhausted):
        live.accounts()


def test_public_market_catalogue_is_read_without_the_key() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"data": [{"market_id": "binance|BTCUSDT"}]})

    c = client(handler, max_wait_s=0)
    for _ in range(30):
        assert c.markets()[0]["market_id"] == "binance|BTCUSDT"
    assert seen == [None] * 30
    c.accounts()  # the key's own budget is untouched
    assert seen[-1] == "Bearer fp_test_guide"


def test_retry_after_is_respected_with_jitter(_no_sleep: list[float]) -> None:
    replies = [
        httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {"code": "rate_limited"}}),
        httpx.Response(503, headers={"Retry-After": "1"}),
        httpx.Response(200, json={"data": [{"id": "a"}]}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return replies.pop(0)

    assert client(handler).accounts() == [{"id": "a"}]
    assert len(_no_sleep) == 2 and _no_sleep[0] >= 2 and _no_sleep[1] >= 1


def test_long_retry_after_is_reported_not_waited(_no_sleep: list[float]) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(
            429,
            headers={"Retry-After": "60", "X-RateLimit-Scope": "api_key", "X-Request-Id": "rid-1"},
            json={"error": {"code": "rate_limited", "message": "slow down"}},
        )

    with pytest.raises(RateBudgetExhausted) as err:
        client(handler).accounts()
    assert len(calls) == 1 and not _no_sleep
    assert err.value.details["retry_after_s"] == 60 and err.value.details["scope"] == "api_key"
    assert err.value.details["request_id"] == "rid-1"


def test_rate_limit_warning_is_kept_for_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"X-RateLimit-Warning": "over 30 GET/min; use /v1/stream"}, json={"data": []}
        )

    c = client(handler)
    c.accounts()
    assert c.rate_warning() is not None and "30 GET" in c.rate_warning()["warning"]  # type: ignore[index]
    assert mfp_api.rate_warning("fp_test_guide") is not None
    assert mfp_api.rate_warning("fp_test_other") is None


@pytest.mark.parametrize(
    ("status", "code", "needle"),
    [
        (403, "sandbox_access_expired", "90 days"),
        (403, "insufficient_scope", "affiliate"),
        (404, "account_not_found", "account boundary"),
        (401, "invalid_api_key", "use https://sandbox.myfundedperpetuals.com"),
    ],
)
def test_errors_keep_the_api_code_and_explain_it(status: int, code: str, needle: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={
                "error": {
                    "code": code,
                    "message": f"{code}: use https://sandbox.myfundedperpetuals.com",
                    "request_id": "rid-9",
                }
            },
        )

    with pytest.raises(ProviderError) as err:
        client(handler).account("acc_1")
    assert needle in str(err.value)
    assert err.value.details["code"] == code and err.value.details["request_id"] == "rid-9"
    assert "fp_test_guide" not in str(err.value)


ACCOUNT = {
    "id": "acc_1",
    "starting_balance": 100000,
    "risk": {
        "requirements": {
            "daily_loss_pct": 3,
            "max_drawdown_pct": 5,
            "profit_target_pct": 10,
            "consistency_pct": None,
            "minimum_trading_days": None,
        }
    },
}


def test_effective_rules_come_from_the_trading_policy() -> None:
    policy = {
        "fee_exempt": False,
        "account_rules": [
            {"id": "max-daily-loss", "parameters": {"pct": 4}},
            {"id": "max-drawdown", "parameters": {"pct": 6, "type": "static"}},
            {"id": "profit-target", "parameters": {"pct": 8}},
            {"id": "consistency", "parameters": {"pct": 0}},
        ],
    }
    p = rules_to_params(ACCOUNT, policy)
    assert (p.daily_loss_pct, p.max_drawdown_pct, p.profit_target_pct) == (0.04, 0.06, 0.08)
    assert p.consistency_max_day_share is None  # a zero percentage disables the rule
    assert p.daily_reset_timezone == "America/New_York" and p.daily_reset_hour == 0
    # without account_rules the requirements fill in; a null drawdown cannot be simulated
    assert rules_to_params(ACCOUNT, {}).daily_loss_pct == 0.03
    no_dd = {**ACCOUNT, "risk": {"requirements": {**ACCOUNT["risk"]["requirements"], "max_drawdown_pct": None}}}
    with pytest.raises(ValidationFailed):
        rules_to_params(no_dd, {})


def test_fill_paging_stops_at_the_budget_and_keeps_the_newest(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {"": ("c1", [{"id": "f1"}]), "c1": ("c2", [{"id": "f2"}]), "c2": (None, [{"id": "f3"}])}

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor", "")
        nxt, data = pages[cursor]
        return httpx.Response(200, json={"data": data, "has_more": nxt is not None, "next_cursor": nxt})

    c = client(handler, max_wait_s=0)
    c._budget.cap = 2  # only two reads left this minute
    fills = mfp_history.fetch_fills(c, "acc_1")
    assert [f["id"] for f in fills] == ["f1", "f2"] and "acc_1" in mfp_history._BUDGET_STOPPED


def test_account_reads_are_shared_for_a_short_while(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/trading-policy"):
            return httpx.Response(200, json={"data": {"account_rules": []}})
        if request.url.path == "/v1/fills":
            return httpx.Response(200, json={"data": [], "has_more": False})
        return httpx.Response(200, json={"data": ACCOUNT})

    c = client(handler)
    mfp_history.load_account(c, "acc_1")
    n = len(calls)
    mfp_history.load_account(c, "acc_1")
    assert len(calls) == n == 3  # account, policy, fills; the second visit costs nothing
