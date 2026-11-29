from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from nexus.risk import copilot

from ..unit.test_copilot import FEED, FakeFeed, mfp  # noqa: F401  (fixture)
from .conftest import Ctx


class NoStream:
    def __init__(self, *a: Any, **kw: Any) -> None:
        self.version = 0
        self.state = "unavailable"

    def start(self) -> NoStream:
        return self

    def close(self) -> None:
        pass

    def status(self) -> dict[str, Any]:
        return {"state": "unavailable", "reason": "test", "version": 0, "events": []}


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch, mfp: list[str]) -> Iterator[list[str]]:  # noqa: F811
    monkeypatch.setattr(copilot, "HyperliquidFeed", lambda *a, **kw: FakeFeed(FEED))
    monkeypatch.setattr(copilot, "shared_stream", lambda *a, **kw: NoStream())
    monkeypatch.setattr(copilot, "release_stream", lambda s: s.close())
    yield mfp


def test_copilot_route_is_read_only_and_never_echoes_the_key(api: Ctx, offline: list[str]) -> None:
    r = api.post("/api/v1/risk/mfp/copilot", who="viewer", json={"api_key": "fp_test_copilot_secret"})
    assert r.status_code == 200, r.text
    v = r.json()
    assert all(s.startswith("GET ") for s in offline) and "fp_test_copilot_secret" not in r.text
    assert v["status"] == "simulated" and 0 <= v["breach"]["p"] <= 1 and v["stream"]["state"] == "unavailable"
    assert {m["symbol"] for m in v["markets"]} >= {"BTC", "ETH", "SOL"}


def test_what_if_route(api: Ctx, offline: list[str]) -> None:
    body = {
        "api_key": "fp_test_k",
        "target": 0.1,
        "order": {"market_id": "binance|SOLUSDT", "side": "sell", "stop_pct": 1.5},
    }
    r = api.post("/api/v1/risk/mfp/copilot/what-if", who="viewer", json=body)
    assert r.status_code == 200, r.text
    w = r.json()["what_if"]
    assert w["side"] == "sell" and w["stop"] > w["price"] and w["max_size"] >= 0
    bad = {**body, "order": {"market_id": "binance|SOLUSDT", "side": "hold"}}
    assert api.post("/api/v1/risk/mfp/copilot/what-if", json=bad).status_code == 422


def test_calibration_report_is_published(api: Ctx) -> None:
    r = api.get("/api/v1/risk/copilot/calibration", who="viewer")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["kind"] == "pajoru.breach_calibration" and "rows" not in rep
    assert rep["data"]["all_checksums_verified"] is True and rep["situations"] >= 1000
    assert set(rep["scores"]) == {"copilot", "gaussian_constant_vol", "no_in_minute_correction", "stop_rule"}
