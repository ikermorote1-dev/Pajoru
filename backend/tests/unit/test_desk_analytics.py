"""Desk analytics computed from fills and trades."""

from __future__ import annotations

import pytest

from nexus.risk import desk_analytics as da
from nexus.risk.mfp_history import AccountData, RoundTrip
from nexus.risk.rules import RuleParams

H = 3_600_000
NOW = 1_000 * H
RULES = RuleParams(account_size=100_000, profit_target_pct=0.08, max_drawdown_pct=0.06, daily_loss_pct=0.04)


def fill(t: int, symbol: str, side: str, after: float, side_after: str, price: float = 100.0, **kw: object) -> dict:
    return {
        "settled_at": t,
        "symbol": symbol,
        "market_id": f"binance|{symbol}USDT",
        "side": side,
        "size": 1,
        "fill_price": price,
        "notional": price,
        "position_size_after": after,
        "position_side_after": side_after,
        "fee": 0.1,
        "realized_pnl": 0.0,
        **kw,
    }


def trade(k: int, net_r: float, market: str = "BTC") -> RoundTrip:
    return RoundTrip(
        market=market,
        side="long",
        opened_at=k * H,
        closed_at=k * H + H // 2,
        entry_price=100.0,
        size=1.0,
        realized_pnl=net_r * 100.0,
        fees=0.0,
        r=net_r,
    )


def account(equity: float = 101_000.0, floor: float = 96_500.0) -> dict:
    return {
        "id": "a1",
        "account_number": "FP-1234",
        "starting_balance": 100_000,
        "risk": {
            "equity": equity,
            "daily_loss_floor": floor,
            "margin_used": 2_000.0,
            "marks_complete": True,
            "remaining_profit_equity": 7_000.0,
        },
    }


def test_summary_uses_the_daily_floor_for_today() -> None:
    data = AccountData(account(), RULES, [], [trade(1, 1.5), trade(2, -1.0)], "stop")
    s = da.summary(data)
    assert s["all_time_pnl"] == pytest.approx(1_000.0)
    assert s["today_pnl"] == pytest.approx(101_000 - (96_500 + 4_000))  # floor + 4 % of the start
    assert s["win_rate"] == 0.5 and s["margin_in_use"] == pytest.approx(2_000 / 101_000)


def test_recent_fills_say_what_each_fill_did() -> None:
    fills = [
        fill(NOW - 5 * H, "BTC", "buy", 1, "long"),
        fill(NOW - 4 * H, "BTC", "buy", 2, "long"),
        fill(NOW - 3 * H, "BTC", "sell", 1, "long"),
        fill(NOW - 2 * H, "BTC", "sell", 1, "short"),
        fill(NOW - 1 * H, "BTC", "buy", 0, "flat", bracket_role="stop_loss", reduce_only=True),
    ]
    actions = [f["action"] for f in da.recent_fills(fills)]
    assert actions == ["close", "flip", "reduce", "add", "open"]  # newest first
    assert da.recent_fills(fills)[0]["exit"] == "stop_loss"


def test_fill_grid_buckets_the_last_day_by_hour() -> None:
    fills = [
        fill(NOW - 30 * H, "ETH", "buy", 1, "long"),
        fill(NOW - H // 2, "ETH", "buy", 1, "long"),
        fill(NOW - H // 2, "ETH", "sell", 0, "flat"),
    ]
    g = da.fill_grid(fills, NOW)
    assert g["fills"] == 2 and len(g["rows"]) == 2
    buy = next(r for r in g["rows"] if r["side"] == "buy")
    assert buy["counts"][-1] == 1 and sum(buy["counts"]) == 1  # the 30-hour-old fill is outside the grid
    assert g["both_sides_share"] == 1.0


def test_market_rank_needs_five_trades_for_a_t_statistic() -> None:
    trades = [trade(k, r, "BTC") for k, r in enumerate([1.0, 0.8, 1.2, 0.9, 1.1])] + [trade(9, -5.0, "SOL")] * 2
    rank = da.market_rank(trades)
    assert rank[0]["market"] == "BTC" and rank[0]["t"] > 5
    assert rank[1]["market"] == "SOL" and rank[1]["t"] is None


def test_kalman_level_tracks_the_mean_r() -> None:
    rs = [1.0, -1.0] * 40  # mean 0
    f = da.edge_filter([trade(k, r) for k, r in enumerate(rs)])
    assert f is not None and abs(f["level"]) < 0.3 and 0.2 < f["p_positive"] < 0.8
    good = da.edge_filter([trade(k, r) for k, r in enumerate([2.0, -1.0] * 40)])
    # a local-level filter weighs roughly the last 50 trades, so its band stays wide: about ±0.55 R here
    assert good is not None and good["level"] == pytest.approx(0.5, abs=0.25) and good["p_positive"] > 0.7
    assert da.edge_filter([trade(1, 1.0)]) is None


def test_exposure_path_nets_long_and_short() -> None:
    path = da.exposure_path(
        [
            fill(1, "BTC", "buy", 2, "long", 100.0),
            fill(2, "ETH", "sell", 1, "short", 50.0),
            fill(3, "BTC", "sell", 0, "flat", 100.0),
        ]
    )
    assert [p["net"] for p in path] == [200.0, 150.0, -50.0]


def test_pass_path_needs_twenty_trades_and_stays_in_range() -> None:
    few = AccountData(account(), RULES, [], [trade(k, 1.0) for k in range(5)], "stop")
    assert da.pass_path(few)["available"] is False
    rs = [1.6, -1.0, -1.0, 1.8, -1.0] * 6
    data = AccountData(account(), RULES, [], [trade(k, r) for k, r in enumerate(rs)], "stop")
    out = da.pass_path(data, days=10)
    assert out["available"] is True and len(out["points"]) == 30
    assert all(0.0 <= p["p_pass"] <= 1.0 for p in out["points"])
