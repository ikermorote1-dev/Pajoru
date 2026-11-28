"""Pass Map: the grid reproduces the simulator, is monotone under common random numbers, and places a
trader's position consistently with the map's units."""

from __future__ import annotations

import numpy as np
import pytest

from nexus.butterfly.prop_challenge import TradeModel, simulate_level
from nexus.core.errors import ValidationFailed
from nexus.risk.pass_map import (
    bilinear,
    breakeven_win_rate,
    expectancy,
    first_crossing,
    pass_map,
    position_from_r,
    simulate_grid,
)
from nexus.risk.profiles import BUILTIN_PROFILES
from nexus.risk.rules import RuleParams

SIG = RuleParams(**{**next(p for p in BUILTIN_PROFILES if p["id"] == "mfp-signature")["params"], "account_size": 1e5})
WS = (0.3, 0.4, 0.5, 0.6)
BS = (0.75, 1.5, 2.25, 3.0)


def _grid(**kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "risk_per_trade": 0.005,
        "trades_per_day": 3.0,
        "poisson_trades": True,
        "stop_distance_pct": 0.01,
        "hold_hours": 4.0,
        "n_paths": 600,
        "max_days": 60,
        "seed": 5,
    }
    args.update(kw)
    return simulate_grid(SIG, WS, BS, **args)  # type: ignore[arg-type]


def test_one_cell_map_is_exactly_the_simulator() -> None:
    g = simulate_grid(
        SIG,
        (0.45,),
        (1.6,),
        risk_per_trade=0.005,
        trades_per_day=3.0,
        poisson_trades=True,
        stop_distance_pct=0.01,
        hold_hours=4.0,
        n_paths=1500,
        max_days=60,
        seed=7,
    )
    model = TradeModel(kind="parametric", win_rate=0.45, reward_risk=1.6, trades_per_day=3.0, hold_hours=4.0)
    o = simulate_level(SIG, model, 0.005, n_paths=1500, max_days=60, seed=7)
    assert g["p_pass"][0, 0] == o.p_pass  # type: ignore[index]
    assert g["p_fail_daily"][0, 0] == o.p_fail_daily  # type: ignore[index]
    assert g["p_fail_drawdown"][0, 0] == o.p_fail_drawdown  # type: ignore[index]
    assert g["median_days_to_pass"][0][0] == o.median_days_to_pass  # type: ignore[index]


def test_common_random_numbers_make_the_map_monotone_under_a_static_drawdown() -> None:
    # Same draws in every cell: a higher win rate or payoff turns some losses into (bigger) wins on every path,
    # so with a static floor no path can do worse. The shares must therefore never decrease along either axis.
    z = _grid()["p_pass"]
    assert np.all(np.diff(z, axis=0) >= 0) and np.all(np.diff(z, axis=1) >= 0)  # type: ignore[call-overload]
    assert z[0, 0] == 0.0 and z[-1, -1] > 0.95  # type: ignore[index]


def test_layers_add_up_and_the_cost_is_commission_plus_swap() -> None:
    g = _grid()
    total = g["p_pass"] + g["p_fail_daily"] + g["p_fail_drawdown"] + g["p_unresolved"]  # type: ignore[operator]
    np.testing.assert_allclose(total, 1.0)
    # 2 fills × 0.03 % ÷ 1 % stop + 0.03 %/day × 4 h ÷ 24 ÷ 1 % stop
    assert g["cost_r"] == pytest.approx(2 * 0.0003 / 0.01 + 0.0003 * 4 / 24 / 0.01)


def test_breakeven_and_expectancy_agree() -> None:
    for b in (0.5, 1.0, 2.0, 3.5):
        for c in (0.0, 0.065):
            assert expectancy(breakeven_win_rate(b, c), b, c) == pytest.approx(0.0)
    assert breakeven_win_rate(1.0, 0.0) == 0.5


def test_bilinear_is_exact_on_nodes_and_linear_between() -> None:
    xs, ys = np.array([1.0, 2.0, 3.0]), np.array([0.1, 0.2])
    z = np.array([[0.0, 1.0, 2.0], [10.0, 11.0, 12.0]])
    assert bilinear(z, xs, ys, np.array([2.0]), np.array([0.2]))[0] == pytest.approx(11.0)
    assert bilinear(z, xs, ys, np.array([1.5]), np.array([0.15]))[0] == pytest.approx(5.5)
    assert bilinear(z, xs, ys, np.array([9.0]), np.array([0.0]))[0] == pytest.approx(2.0)  # clipped


def test_first_crossing_interpolates() -> None:
    xs = np.array([0.3, 0.4, 0.5])
    assert first_crossing(xs, np.array([0.1, 0.3, 0.7]), 0.5) == (pytest.approx(0.45), False)
    assert first_crossing(xs, np.array([0.6, 0.7, 0.8]), 0.5) == (0.3, True)
    assert first_crossing(xs, np.array([0.1, 0.2, 0.3]), 0.5) == (None, False)


def test_position_uses_the_average_loss_as_one_unit() -> None:
    r = [1.0, 1.0, -0.5, -0.5, -0.5] * 4
    pos = position_from_r(r, n_boot=300, seed=1)
    assert pos["win_rate"] == pytest.approx(0.4) and pos["average_loss_r"] == pytest.approx(0.5)
    assert pos["payoff"] == pytest.approx(2.0)  # 1 R win ÷ 0.5 R average loss
    assert min(pos["scaled_r"]) == pytest.approx(-1.0)
    lo, hi = np.quantile(pos["boot_win_rate"], [0.025, 0.975])
    assert lo < 0.4 < hi
    # every resample of a two-valued sample has payoff exactly 2
    np.testing.assert_allclose(pos["boot_payoff"], 2.0)


def test_position_needs_wins_losses_and_enough_trades() -> None:
    with pytest.raises(ValidationFailed):
        position_from_r([1.0, -1.0] * 4, n_boot=10, seed=0)
    with pytest.raises(ValidationFailed):
        position_from_r([1.0] * 30, n_boot=10, seed=0)


def test_map_with_trades_places_the_point_and_its_cloud() -> None:
    rng = np.random.default_rng(3)
    win = rng.random(400) < 0.45
    r = np.where(win, 2.0, -1.0)
    res = pass_map(
        SIG, risk_per_trade=0.005, trades_per_day=3, r_multiples=r.tolist(), costs_in_trades=True, n_paths=300
    )
    v = res.value
    assert res.status.value == "simulated" and v["cost_per_trade_r"] == 0.0  # costs already in R
    pos = v["position"]
    assert pos["win_rate"] == pytest.approx(win.mean()) and pos["payoff"] == pytest.approx(2.0)
    assert len(pos["cloud"]) == 400 and pos["cloud_summary"]["undefined"] == 0
    assert pos["p_pass_two_outcome"]["status"] == "simulated" and "p_pass_own_trades" in pos
    # a two-outcome sample: the binary model and the own-trades simulation are the same distribution
    a, b = pos["p_pass_two_outcome"]["p_pass"], pos["p_pass_own_trades"]["p_pass"]
    assert abs(a - b) < 0.05
    # the needed win rate at the trader's payoff matches the map's own threshold line at that payoff
    req = next(x for x in v["required_win_rate"] if x["payoff"] == 2.0)
    assert pos["needed_win_rate"] == pytest.approx(req["win_rate"], abs=1e-4)
    assert pos["margin_over_breakeven"] == pytest.approx(req["win_rate"] - 1 / 3, abs=1e-4)


def test_map_keeps_working_with_too_few_trades() -> None:
    res = pass_map(SIG, risk_per_trade=0.005, trades_per_day=1, r_multiples=[1.0, -1.0, 2.0, -1.0], n_paths=100)
    assert res.value["position"]["unavailable"].startswith("a position needs at least 10 trades")
    assert any("at least 10 trades" in w for w in res.warnings)
    assert len(res.value["layers"]["p_pass"]) == 25


def test_manual_point_and_input_validation() -> None:
    res = pass_map(SIG, risk_per_trade=0.005, trades_per_day=3, point=(0.45, 1.6), n_paths=200, win_rates=WS)
    pos = res.value["position"]
    assert pos["source"] == "manual" and "cloud" not in pos and pos["trades"] is None
    with pytest.raises(ValidationFailed):
        pass_map(SIG, risk_per_trade=0.005, trades_per_day=3, win_rates=(0.5, 0.4, 0.6))
    with pytest.raises(ValidationFailed):
        pass_map(SIG, risk_per_trade=0.005, trades_per_day=3, point=(0.5, 1.0), r_multiples=[1.0] * 20)
    with pytest.raises(ValidationFailed):
        pass_map(SIG, risk_per_trade=0.5, trades_per_day=3)
