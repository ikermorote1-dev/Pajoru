"""Risk Copilot service: reads the account through GET requests, finds stops and targets in working orders,
maps markets to a validated price feed, estimates equity between snapshots and answers what-if orders."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import numpy as np
import pytest

from nexus.core.errors import ValidationFailed
from nexus.data.providers.base import HttpClient
from nexus.risk import copilot, mfp_api
from nexus.risk.breach import Model


class FakeFeed:
    def __init__(self, mids: dict[str, float]) -> None:
        self._mids = mids
        self.calls = 0

    def mids(self) -> dict[str, float]:
        self.calls += 1
        return dict(self._mids)

    def minutes(self, coin: str, start_ms: int, end_ms: int) -> tuple[np.ndarray, np.ndarray]:
        rng = np.random.default_rng(sum(map(ord, coin)))
        ts = np.arange(end_ms - 3 * 1440 * 60_000, end_ms, 60_000, dtype=np.int64)
        c = self._mids[coin] * np.exp(np.cumsum(rng.normal(0, 0.0008, len(ts))) - 0)
        return ts, c / c[-1] * self._mids[coin]


ACCOUNT = {
    "id": "acc1",
    "account_number": "FP-00000001",
    "status": "active",
    "risk": {
        "marks_complete": True,
        "equity": 99_000.0,
        "daily_loss_floor": 96_000.0,
        "max_drawdown_floor": 94_000.0,
    },
}
BTC_POS = {"market_id": "binance|BTCUSDT", "symbol": "BTC", "provider": "binance", "side": "long", "size": 20.0}
ETH_POS = {"market_id": "binance|ETHUSDT", "symbol": "ETH", "provider": "binance", "side": "short", "size": 40.0}
POSITIONS = [{**BTC_POS, "entry_price": 99.0}, {**ETH_POS, "entry_price": 50.0}]
ORDERS = [
    {"market_id": "binance|BTCUSDT", "reduce_only": True, "trigger_price": 97.0, "bracket_role": "stop_loss"},
    {"market_id": "binance|BTCUSDT", "reduce_only": True, "trigger_price": 95.0, "bracket_role": "stop_loss"},
    {"market_id": "binance|BTCUSDT", "reduce_only": True, "trigger_price": 106.0, "bracket_role": "take_profit"},
    {"market_id": "binance|BTCUSDT", "reduce_only": False, "trigger_price": 98.5, "type": "stop_market"},
]
MARKETS = [
    {"market_id": "binance|BTCUSDT", "symbol": "BTC", "provider": "binance", "coin": "BTCUSDT"},
    {"market_id": "binance|ETHUSDT", "symbol": "ETH", "provider": "binance", "coin": "ETHUSDT"},
    {"market_id": "binance|SOLUSDT", "symbol": "SOL", "provider": "binance", "coin": "SOLUSDT"},
]
QUOTES = {"binance|BTCUSDT": 100.0, "binance|ETHUSDT": 50.0, "binance|SOLUSDT": 20.0}


@pytest.fixture
def mfp(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"data": [ACCOUNT]})
        if path == "/v1/accounts/acc1":
            return httpx.Response(200, json={"data": ACCOUNT})
        if path == "/v1/positions":
            return httpx.Response(200, json={"data": POSITIONS})
        if path == "/v1/orders":
            return httpx.Response(200, json={"data": ORDERS})
        if path == "/v1/markets":
            return httpx.Response(200, json={"data": MARKETS})
        if path.endswith("/quote"):
            mid = next(v for k, v in QUOTES.items() if k.split("|")[1] in path)
            return httpx.Response(200, json={"data": {"mid": mid}})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": path}})

    monkeypatch.setattr(
        mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
    )
    copilot.reset_sessions()
    yield seen
    copilot.reset_sessions()


FEED = {"BTC": 100.0, "ETH": 50.0, "SOL": 20.0}


def test_view_reads_the_account_and_prices_the_breach(mfp: list[str]) -> None:
    out = copilot.view("fp_test_k", feed=FakeFeed(FEED), use_stream=False, model=Model(n_paths=800, seed=1))
    assert all(s.startswith("GET ") for s in mfp)
    acc = out["account"]
    assert acc["floor"] == 96_000 and acc["binding"] == "daily_loss" and 1 <= acc["minutes_to_reset"] <= 1440
    assert out["status"] == "simulated" and 0 <= out["breach"]["p"] <= 1 and out["breach"]["fan"]
    btc, eth = out["positions"]
    assert btc["feed"] == "BTC" and btc["stop"] == 97.0 and btc["take"] == 106.0  # nearest reduce-only levels
    assert eth["stop"] is None and out["stops"]["unprotected"] == ["ETH"]
    assert btc["unrealized"] == pytest.approx(20.0) and btc["loss_at_stop"] > 60
    assert out["stream"]["state"] == "disabled" and out["notes"]
    steps = [t["step"] for t in out["trace"]]
    assert steps[:6] == ["session", "read", "prices", "map", "history", "simulate"]
    assert all(t["ms"] >= 0 for t in out["trace"]) and out["trace"][-1]["at_ms"] >= out["trace"][0]["at_ms"]
    corr = out["correlation"]
    assert corr["markets"] == ["BTC", "ETH"] and corr["matrix"][0][0] == 1.0
    assert corr["matrix"][0][1] == corr["matrix"][1][0]


def test_equity_moves_with_prices_between_snapshots(mfp: list[str]) -> None:
    feed = FakeFeed(FEED)
    first = copilot.view("fp_test_k", feed=feed, use_stream=False, model=Model(n_paths=300, seed=1))
    assert first["account"]["equity_status"] == "observed"
    feed._mids["BTC"] = 101.0  # +1 on a 20-unit long, before the next account snapshot
    copilot._SESSIONS[next(iter(copilot._SESSIONS))].mids_at = 0.0
    second = copilot.view("fp_test_k", feed=feed, use_stream=False, model=Model(n_paths=300, seed=1))
    assert second["account"]["equity"] == pytest.approx(99_020.0)
    assert second["account"]["equity_status"] == "estimated"


def test_what_if_finds_a_size_under_the_target(mfp: list[str]) -> None:
    order = {"market_id": "binance|SOLUSDT", "side": "buy", "stop_pct": 2.0, "size": 50.0}
    out = copilot.view(
        "fp_test_k", order=order, target=0.10, feed=FakeFeed(FEED), use_stream=False, model=Model(n_paths=600, seed=2)
    )
    w = out["what_if"]
    assert w["feed"] == "SOL" and w["stop"] == pytest.approx(19.6)
    assert w["max_size"] > 0 and w["p_at_max_size"] <= 0.10 and 0 <= w["p_with_order"] <= 1
    fill = 19.6 * 0.9995
    assert w["loss_at_stop"] == pytest.approx(50 * (20.0 - fill) + 0.0003 * 50 * fill, abs=0.01)


def test_a_feed_far_from_the_quote_is_refused(mfp: list[str]) -> None:
    far = FakeFeed({**FEED, "ETH": 60.0, "SOL": 30.0})
    out = copilot.view("fp_test_k", feed=far, use_stream=False, model=Model(n_paths=100))
    assert any("within 3 %" in n for n in out["notes"])  # the held position is not priced from a wrong feed
    order = {"market_id": "binance|SOLUSDT", "side": "buy", "stop_pct": 1.0}
    with pytest.raises(ValidationFailed, match="within 3 %"):
        copilot.view("fp_test_k", order=order, feed=far, use_stream=False, model=Model(n_paths=100))


def test_levels_and_candidates_and_reset() -> None:
    stop, take = copilot._levels(ORDERS, "binance|BTCUSDT", 1, 100.0)
    assert (stop, take) == (97.0, 106.0)
    assert copilot._levels(ORDERS, "binance|BTCUSDT", -1, 100.0) == (None, None)  # no levels on the short side
    assert copilot.hl_candidates({"symbol": "XAU", "provider": "binance"})[0] == "xyz:GOLD"
    assert copilot.hl_candidates({"symbol": "1000PEPE"})[:3] == ["1000PEPE", "kPEPE", "xyz:1000PEPE"]
    assert copilot.hl_candidates({"symbol": "BTC", "provider": "hyperliquid", "coin": "BTC"}) == ["BTC"]
    midnight_ny = 1_795_928_400_000  # 2026-11-29 00:00 New York (05:00 UTC)
    assert copilot.minutes_to_reset(midnight_ny - 60_000)[0] == 1
    assert copilot.minutes_to_reset(midnight_ny)[0] == 1440
    # days when New York changes clocks are 23 and 25 hours long
    spring, autumn = 1_772_946_000_000, 1_793_505_600_000  # 2026-03-08 and 2026-11-01, 00:00 New York
    assert copilot.minutes_to_reset(spring)[0] == 23 * 60 and copilot.minutes_to_reset(autumn)[0] == 25 * 60


def test_a_stop_the_price_already_crossed_is_treated_as_filled(mfp: list[str]) -> None:
    crossed = {"market_id": "binance|ETHUSDT", "reduce_only": True, "trigger_price": 49.0, "bracket_role": "stop_loss"}
    ORDERS.append(crossed)
    try:
        out = copilot.view("fp_test_k", feed=FakeFeed(FEED), use_stream=False, model=Model(n_paths=300, seed=1))
    finally:
        ORDERS.remove(crossed)
    eth = next(r for r in out["positions"] if r["symbol"] == "ETH")
    assert eth["stop_status"] == "crossed" and eth["stop"] == 49.0 and eth["p_stop"] == 1.0
    assert out["stops"]["unprotected"] == [] and any("through its stop" in n for n in out["notes"])
    assert out["account"]["equity"] == pytest.approx(99_000 - 40 * 50 * (0.0005 + 0.0003))
    assert out["correlation"]["markets"] == ["BTC", "ETH"]


def test_a_market_without_a_feed_degrades_conservatively(mfp: list[str]) -> None:
    feed = {k: v for k, v in FEED.items() if k != "ETH"}  # ETH has no public price
    out = copilot.view("fp_test_k", feed=FakeFeed(feed), use_stream=False, model=Model(n_paths=300, seed=1))
    eth = next(r for r in out["positions"] if r["symbol"] == "ETH")
    assert eth["stop_status"] == "unpriced" and eth["feed"] is None and eth["p_stop"] is None
    assert out["breach"]["complete"] is False and "ETH" in out["stops"]["unprotected"]
    assert any("lower bound" in n for n in out["notes"])
    crossed = {"market_id": "binance|ETHUSDT", "reduce_only": True, "trigger_price": 51.0, "bracket_role": "stop_loss"}
    ORDERS.append(crossed)
    try:
        copilot.reset_sessions()
        out = copilot.view("fp_test_k", feed=FakeFeed(feed), use_stream=False, model=Model(n_paths=300, seed=1))
    finally:
        ORDERS.remove(crossed)
    eth = next(r for r in out["positions"] if r["symbol"] == "ETH")
    assert out["breach"]["complete"] is True and eth["stop"] == 51.0
    # short 40 at 50 stopped at 51: 40 × 1 plus slippage and commission is deducted from equity up front
    assert out["account"]["equity"] < 99_000 - 40 and any("assumed to fill" in n for n in out["notes"])
