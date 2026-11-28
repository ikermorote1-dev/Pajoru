from __future__ import annotations

from .conftest import Ctx


def test_strategies_catalogue(api: Ctx) -> None:
    body = api.get("/api/v1/botlab/strategies", who="viewer").json()
    assert {s["id"] for s in body["items"]} == {"ema_cross", "breakout", "rsi_reversion"}
    assert body["cost_presets"]["myfundedperps_crypto"]["commission_per_fill"] == 0.0003


def test_backtest_returns_an_out_of_sample_verdict(api: Ctx) -> None:
    body = {
        "series_ids": [api.series["SYN-BTC"], api.series["SYN-ETH"], api.series["SYN-SOL"]],
        "timeframe": "1h",
        "strategy": "breakout",
        "grid": {"lookback": [10, 20, 40]},
        "risk": {"profile_id": "mfp-signature", "account_size": 100000},
    }
    r = api.post("/api/v1/botlab/backtest", who="viewer", json=body)
    assert r.status_code == 200, r.text
    res = r.json()
    v = res["value"]
    assert res["status"] == "simulated" and res["provenance"]["method_id"] == "botlab.backtest"
    assert len(res["provenance"]["data_snapshots"]) == 3
    assert v["combinations"] == 3 and v["chosen"]["lookback"] in (10, 20, 40)
    assert v["verdict"]["code"] in ("edge_survived", "inconclusive", "no_edge", "too_few_trades")
    assert {"train", "test", "grid", "per_market_test", "cumulative_r", "challenge_test"} <= set(v)
    assert len(v["test_r"]) == v["test"]["trades"]  # handed to the Pass Map
    if v["test_r"]:
        assert v["test_trades_per_day"] > 0 and v["test_avg_hold_hours"] >= 0
    assert any("synthetic" in w for w in res["warnings"])


def test_backtest_validates_inputs(api: Ctx) -> None:
    sid = api.series["SYN-BTC"]
    assert api.post("/api/v1/botlab/backtest", json={"series_ids": [sid], "strategy": "magic"}).status_code == 422
    too_many = {
        "series_ids": [sid],
        "timeframe": "1h",
        "strategy": "breakout",
        "grid": {"lookback": list(range(2, 60))},
    }
    assert api.post("/api/v1/botlab/backtest", json=too_many).status_code == 422
