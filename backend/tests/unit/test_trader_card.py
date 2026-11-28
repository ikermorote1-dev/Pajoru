"""Trader Card: figures match the fills, verdicts need evidence, the fingerprint is order-independent, and the
card never claims more than the data supports."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from nexus.risk import mfp_api, mfp_history
from nexus.risk.trader_card import card_from, edge_verdict, mask_account_number

from ..conftest import FIXTURES

T0 = 1_790_000_000_000
H = 3_600_000


def _trade(k: int, win: bool, *, market: str = "binance|BTCUSDT") -> list[dict[str, Any]]:
    """One long round trip of 500 units: 1-point stop, exit +2 (win, +1000) or −1 (loss, −500); 25 per fill."""
    pnl = 1000.0 if win else -500.0
    base = {"market_id": market, "symbol": market.split("|")[1].replace("USDT", ""), "status": "filled", "size": 500}
    t = T0 + k * 5 * H
    return [
        {
            **base,
            "id": f"o{k:04d}",
            "side": "buy",
            "fill_price": 100,
            "fee": 25.0,
            "realized_pnl": 0,
            "position_side_after": "long",
            "position_size_after": 1,
            "attached_stop_loss_price": 99,
            "settled_at": t,
            "requested_at": t,
        },
        {
            **base,
            "id": f"c{k:04d}",
            "side": "sell",
            "fill_price": 100 + pnl / 500,
            "fee": 25.0,
            "realized_pnl": pnl,
            "position_side_after": "flat",
            "position_size_after": 0,
            "settled_at": t + 2 * H,
            "requested_at": t + 2 * H,
        },
    ]


def _data(wins: list[bool], markets: list[str] | None = None) -> mfp_history.AccountData:
    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())
    ms = markets or ["binance|BTCUSDT"]
    fills = [f for k, w in enumerate(wins) for f in _trade(k, w, market=ms[k % len(ms)])]
    params = mfp_api.rules_to_params(fix["account"], fix["policy"])
    trades = mfp_history.round_trips(list(reversed(fills)))
    basis = mfp_history.assign_r(trades, None)
    account = {**fix["account"], "account_number": "FP-12345678", "balance": fix["account"]["starting_balance"]}
    return mfp_history.AccountData(account, params, list(reversed(fills)), trades, basis)


def test_mask_keeps_only_the_last_four_digits() -> None:
    assert mask_account_number("FP-67784337") == "FP-••••4337"
    assert mask_account_number("12345678") == "••••5678"
    assert mask_account_number(None) is None
    assert mask_account_number("FP-1234") == "FP-••••34"  # a short number is never shown whole


def test_edge_verdict_needs_an_interval_that_excludes_zero() -> None:
    assert edge_verdict(np.full(30, 5.0) + np.linspace(-1, 1, 30), seed=0)["code"] == "positive"
    assert edge_verdict(-np.full(30, 5.0) + np.linspace(-1, 1, 30), seed=0)["code"] == "negative"
    noisy = np.array([10.0, -10.0] * 15)
    assert edge_verdict(noisy, seed=0)["code"] == "undetermined"
    assert edge_verdict(np.full(10, 5.0), seed=0)["code"] == "too_few"
    assert edge_verdict(np.array([]), seed=0)["code"] == "no_trades"


def test_card_figures_match_the_fills() -> None:
    wins = [True, False, False] * 10  # 30 trades: 10 wins of +1000, 20 losses of −500, 50 commission each
    # BTC gets every win and half the losses, ETH the other losses
    card = card_from(_data(wins, ["binance|BTCUSDT", "binance|BTCUSDT", "binance|ETHUSDT"]), environment="sandbox")
    t = card["trades"]
    assert t["count"] == 30 and t["win_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert t["net_pnl"] == pytest.approx(10 * 950 + 20 * -550)
    assert t["commissions"] == pytest.approx(30 * 50)
    assert t["payoff"] == pytest.approx(950 / 550, abs=1e-3)
    assert card["account"]["number"] == "FP-••••5678"
    assert card["environment_note"].startswith("Sandbox account")
    assert card["edge"]["code"] in ("negative", "undetermined") and card["edge"]["status"] == "estimated"
    assert card["best_market"]["name"] == "BTC" and card["worst_market"]["name"] == "ETH"
    assert card["worst_market"]["net"] == pytest.approx(10 * -550)
    assert card["rules_distance"]["breaches"] == 0
    odds = card["odds"]
    assert odds["status"] == "simulated" and odds["basis"] == "own_trades" and 0 <= odds["p_pass"] <= 1
    assert odds["risk_per_trade"] == pytest.approx(550 / card["account"]["starting_balance"], rel=1e-3)
    m = card["map"]
    assert len(m["p_pass"]) == 13 and len(m["p_pass"][0]) == 8
    assert m["point"]["win_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert m["point"]["payoff"] == pytest.approx(950 / 550, abs=1e-3)
    assert 0 < len(m["cloud"]) <= 120
    json.dumps(card)  # the card is plain JSON


def test_short_histories_get_no_odds_and_say_why() -> None:
    card = card_from(_data([True, False, True, False]), environment="sandbox", show_account_number=True)
    assert card["odds"] is None and card["map"] is None and "at least 10" in card["odds_needs"]
    assert card["edge"]["code"] == "too_few" and card["account"]["number"] == "FP-12345678"
    assert card["best_market"] is None  # a single market has no best and worst


def test_fingerprint_depends_on_the_fills_not_their_order() -> None:
    d1 = _data([True, False] * 6)
    d2 = mfp_history.AccountData(d1.account, d1.params, list(reversed(d1.fills)), d1.trades, d1.r_basis)
    a = card_from(d1, environment="sandbox")["fingerprint"]["sha256"]
    b = card_from(d2, environment="sandbox")["fingerprint"]["sha256"]
    assert a == b and len(a) == 64
    changed = [dict(f) for f in d1.fills]
    changed[0]["fill_price"] = 101.5
    d3 = mfp_history.AccountData(d1.account, d1.params, changed, d1.trades, d1.r_basis)
    assert card_from(d3, environment="sandbox")["fingerprint"]["sha256"] != a


def test_no_odds_when_the_real_risk_is_outside_the_simulated_range() -> None:
    data = _data([True, False, False] * 10)
    tiny = mfp_history.AccountData(
        {**data.account, "starting_balance": 1e9}, data.params, data.fills, data.trades, data.r_basis
    )
    card = card_from(tiny, environment="sandbox")
    assert card["odds"] is None and card["map"] is None
    assert "average losing trade is" in card["odds_needs"] and "0.05%" in card["odds_needs"]
