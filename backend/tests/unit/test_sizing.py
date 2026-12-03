"""Optimal risk policy: the dynamic programme, its checks against simulation, and known answers."""

from __future__ import annotations

import numpy as np
import pytest

from nexus.butterfly.prop_challenge import TradeModel, simulate_level
from nexus.core.errors import ValidationFailed
from nexus.risk import sizing
from nexus.risk.rules import RuleParams

SIGNATURE = RuleParams(
    account_size=100_000,
    profit_target_pct=0.10,
    max_drawdown_pct=0.06,
    drawdown_type="static",
    daily_loss_pct=0.03,
    commission_rate_per_fill=0.0003,
    swap_rate_per_day=0.0,
)
FEE = 2 * 0.0003 / 0.01  # two fills on a 1 % stop: 0.06 R per trade


def test_grid_lands_every_threshold_on_a_point() -> None:
    h, down, up, daily, exact = sizing.pick_grid(SIGNATURE)
    assert exact and h == pytest.approx(0.001)
    assert (down, up, daily) == (60, 100, 30)
    odd = RuleParams(account_size=1, profit_target_pct=0.0833, max_drawdown_pct=0.0517, daily_loss_pct=0.0291)
    *_, exact_odd = sizing.pick_grid(odd)
    assert exact_odd is False


def test_r_buckets_keep_the_mean_and_sum_to_one() -> None:
    rng = np.random.default_rng(3)
    r = list(rng.choice([-1.0, -0.6, 1.4, 2.2, 3.0], size=137))
    o = sizing.outcomes_from_r(r)
    assert o.p.sum() == pytest.approx(1.0)
    assert o.expectancy == pytest.approx(float(np.mean(r)))
    assert len(o.r) <= sizing.MAX_ATOMS
    with pytest.raises(ValidationFailed):
        sizing.outcomes_from_r([1.0] * 5)


def test_fixed_risk_matches_the_evaluation_simulator() -> None:
    """Always risking the same amount is a special case; it must agree with the Prop Challenge Simulator."""
    o = sizing.binary_outcomes(0.45, 1.6)
    sol = sizing.solve(SIGNATURE, o, fee_per_risk=FEE, trades_per_day=3, days=20, actions=(0.005,))
    model = TradeModel(
        kind="parametric",
        win_rate=0.45,
        reward_risk=1.6,
        trades_per_day=3,
        poisson_trades=False,
        stop_distance_pct=0.01,
        hold_hours=0.0,
    )
    sim = simulate_level(SIGNATURE, model, 0.005, n_paths=40_000, max_days=20, seed=11)
    se = np.sqrt(sim.p_pass * (1 - sim.p_pass) / 40_000)
    assert sol.fixed_start[0] == pytest.approx(sim.p_pass, abs=4 * se + 0.01)


def test_policy_value_is_confirmed_by_simulation_with_exact_rules() -> None:
    o = sizing.binary_outcomes(0.42, 1.8)
    sol = sizing.solve(SIGNATURE, o, fee_per_risk=FEE, trades_per_day=3, days=30)
    dp = float(sol.start_value[0, sol.down])
    mc = sizing.simulate_policy(sol, SIGNATURE, o, fee_per_risk=FEE, trades_per_day=3, days=30, n_paths=20_000, seed=5)
    assert abs(dp - mc["p_pass"]) < 4 * mc["se"] + 0.01
    # the optimum is at least as good as every fixed risk, by construction of the recursion
    assert dp >= sol.fixed_start.max() - 1e-9


def test_adaptive_policy_beats_the_best_fixed_risk_in_simulation() -> None:
    res = sizing.optimal_sizing(SIGNATURE, sizing.binary_outcomes(0.42, 1.8), hold_hours=0, n_paths=10_000)
    v = res.value
    assert res.status.value == "simulated"
    assert v["optimal"]["p_pass"] > v["best_fixed"]["p_pass"] + 0.05
    assert res.uncertainty is not None and res.uncertainty.low is not None and res.uncertainty.low > 0
    curve = {c["risk"]: c["p_pass"] for c in v["fixed_curve"]}
    assert v["best_fixed"]["risk"] == max(curve, key=lambda r: curve[r])


def test_fair_game_matches_the_optional_stopping_bound() -> None:
    """Fair bets, no fees, target = drawdown = 5 %, risks of 0.5 % or 1 %.

    Losing past the floor costs nothing extra, so the best policy bets big near the floor and small near the
    target. Optional stopping then gives P(pass) = (D + o) / (T + D + o) with o = 0.5 % the largest undershoot,
    i.e. 0.055 / 0.105 = 0.5238, not 0.5. With one risk size there is no undershoot and the answer is 0.5.
    """
    rules = RuleParams(account_size=1, profit_target_pct=0.05, max_drawdown_pct=0.05)
    o = sizing.binary_outcomes(0.5, 1.0)
    one = sizing.solve(rules, o, fee_per_risk=0.0, trades_per_day=5, days=60, actions=(0.01,), with_fixed=False)
    assert one.start_value[0, one.down] == pytest.approx(0.5, abs=1e-6)
    two = sizing.solve(rules, o, fee_per_risk=0.0, trades_per_day=5, days=60, actions=(0.005, 0.01))
    assert two.start_value[0, two.down] == pytest.approx(0.055 / 0.105, abs=0.002)
    assert two.start_value[0, two.down] <= 0.055 / 0.105 + 1e-9


def test_subfair_game_prefers_bold_play() -> None:
    """With a losing edge and no daily limit the best play is the boldest (Dubins & Savage)."""
    rules = RuleParams(account_size=1, profit_target_pct=0.06, max_drawdown_pct=0.06)
    o = sizing.binary_outcomes(0.45, 1.0)
    sol = sizing.solve(rules, o, fee_per_risk=0.0, trades_per_day=3, days=40, actions=(0.0, 0.005, 0.01, 0.03))
    assert sol.actions[sol.start_policy[0, sol.down]] == pytest.approx(0.03)
    assert sol.start_value[0, sol.down] > sol.fixed_start[1] + 0.05


def test_policy_shrinks_near_the_daily_floor() -> None:
    o = sizing.binary_outcomes(0.45, 1.6)
    sol = sizing.solve(SIGNATURE, o, fee_per_risk=FEE, trades_per_day=4, days=20, with_fixed=False)
    s = sol.down  # started the day at the starting balance
    near_floor = s - sol.daily_cells + 3  # 0.3 % above today's floor
    fresh = sol.actions[sol.policy[0, 2, s, s]]
    tight = sol.actions[sol.policy[0, 2, near_floor, s]]
    assert tight < fresh


def test_current_state_from_a_live_account() -> None:
    res = sizing.optimal_sizing(
        SIGNATURE,
        sizing.binary_outcomes(0.45, 1.6),
        days=20,
        n_paths=5_000,
        now={"equity_rel": -0.01, "day_start_rel": 0.005, "trades_left_today": 2},
    )
    now = res.value["now"]
    assert now["state"] == "active" and now["trades_left_today"] == 2
    assert now["risk"] in res.value["actions"] and now["risk_usd"] == pytest.approx(now["risk"] * 100_000)
    assert abs(now["p_pass_dp"] - now["p_pass_mc"]) < 4 * now["se"] + 0.02
    breached = sizing.optimal_sizing(
        SIGNATURE,
        sizing.binary_outcomes(0.45, 1.6),
        days=5,
        n_paths=1_000,
        now={"equity_rel": -0.02, "day_start_rel": 0.011},
    )
    assert breached.value["now"]["state"] == "breached"


def test_rejects_rules_it_cannot_solve() -> None:
    o = sizing.binary_outcomes(0.5, 1.5)
    trailing = RuleParams(account_size=1, profit_target_pct=0.06, max_drawdown_pct=0.04, drawdown_type="trailing_eod")
    with pytest.raises(ValidationFailed, match="static"):
        sizing.optimal_sizing(trailing, o)
    min_days = RuleParams(account_size=1, profit_target_pct=0.06, max_drawdown_pct=0.04, min_trading_days=5)
    with pytest.raises(ValidationFailed, match="minimum"):
        sizing.optimal_sizing(min_days, o)
    with pytest.raises(ValidationFailed):
        sizing.optimal_sizing(SIGNATURE, o, days=120, trades_per_day=10)


def test_advice_just_above_the_daily_floor_is_sane() -> None:
    """A hair above today's floor the advice must come from a live state, and the DP and simulation agree."""
    o = sizing.binary_outcomes(0.42, 1.8)
    for x in (-0.0285, -0.0295, -0.0299):
        res = sizing.optimal_sizing(SIGNATURE, o, days=10, n_paths=4_000, now={"equity_rel": x, "day_start_rel": 0.0})
        now = res.value["now"]
        assert now["state"] == "active"
        assert now["risk"] is not None and now["risk"] < 0.03 - 1e-12  # 3 % here would end the day for sure
        assert abs(now["p_pass_dp"] - now["p_pass_mc"]) < 4 * now["se"] + 0.03


def test_time_limit_caps_the_horizon_and_consistency_is_flagged() -> None:
    rules = SIGNATURE.model_copy(update={"time_limit_days": 7, "consistency_max_day_share": 0.4})
    res = sizing.optimal_sizing(rules, sizing.binary_outcomes(0.45, 1.6), days=30, n_paths=1_000)
    assert res.value["inputs"]["days"] == 7 and len(res.value["start_of_day"]["risk"]) == 7
    assert any("7 days" in w for w in res.warnings) and any("consistency" in w for w in res.warnings)


def test_gain_interval_uses_paired_paths() -> None:
    res = sizing.optimal_sizing(SIGNATURE, sizing.binary_outcomes(0.42, 1.8), days=20, n_paths=5_000)
    v, u = res.value, res.uncertainty
    assert u is not None and u.standard_error is not None
    independent = (v["optimal"]["se"] ** 2 + v["best_fixed"]["se"] ** 2) ** 0.5
    assert u.standard_error < independent


def test_policy_still_wins_when_the_edge_is_estimated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A small run of the robustness study: the edge comes from 30 sampled trades, both rules are scored on the
    true edge, and the policy is not worse than the fixed risk chosen with the same information."""
    from nexus.risk import policy_study

    monkeypatch.setattr(policy_study, "WIN_RATES", (0.42,))
    monkeypatch.setattr(policy_study, "HISTORIES", (30,))
    cell = policy_study.run_study(reps=3, n_paths=2000)["cells"][0]
    assert cell["gain"] > 0.05 and cell["share_policy_at_least_fixed"] == 1.0
    assert cell["policy"] <= cell["oracle_policy"] + 0.03  # estimating the edge cannot beat knowing it


def test_shipped_robustness_report_is_consistent() -> None:
    import json
    from pathlib import Path

    from nexus.risk import policy_study

    report = json.loads((Path(policy_study.__file__).parent / "data" / "policy_robustness.json").read_text())
    assert len(report["cells"]) == len(policy_study.WIN_RATES) * len(policy_study.HISTORIES)
    assert all(c["gain"] > 0 for c in report["cells"])


def test_blend_moves_from_the_assumption_to_the_own_trades_one_trade_at_a_time() -> None:
    from nexus.risk.sizing import MIN_OWN_TRADES, binary_outcomes, blend_outcomes

    prior = binary_outcomes(0.42, 1.8)
    assert blend_outcomes([], prior) is prior
    own = [1.5, -1.0, -1.0, 2.0, -0.5, -1.0, 0.8]
    for n in range(1, len(own) + 1):
        b = blend_outcomes(own[:n], prior)
        assert b.p.sum() == pytest.approx(1.0) and len(b.r) <= 10
        w = n / MIN_OWN_TRADES
        assert b.expectancy == pytest.approx(w * float(np.mean(own[:n])) + (1 - w) * prior.expectancy)
    # at 19 trades the blend is 95 % the trader's own record: no jump when 20 is reached
    nineteen = [0.4] * 19
    assert blend_outcomes(nineteen, prior).expectancy == pytest.approx(0.95 * 0.4 + 0.05 * prior.expectancy)
    with pytest.raises(ValidationFailed):
        blend_outcomes([0.1] * MIN_OWN_TRADES, prior)
    with pytest.raises(ValidationFailed):
        blend_outcomes([float("nan")], prior)


def test_quick_advice_is_the_same_risk_as_the_full_policy() -> None:
    from nexus.risk.sizing import advise_now, binary_outcomes, optimal_sizing

    p = RuleParams(account_size=100_000, profit_target_pct=0.1, max_drawdown_pct=0.06, daily_loss_pct=0.03)
    o = binary_outcomes(0.45, 1.8)
    for now in (
        {"equity_rel": 0.0, "day_start_rel": 0.0, "trades_left_today": 3},
        {"equity_rel": -0.035, "day_start_rel": -0.01, "trades_left_today": 2},
        {"equity_rel": 0.06, "day_start_rel": 0.07, "trades_left_today": 1},
    ):
        full = optimal_sizing(p, o, trades_per_day=3, days=10, now=now, n_paths=1_000).value["now"]
        quick = advise_now(p, o, trades_per_day=3, days=10, now=now)["now"]
        assert quick["risk"] == full["risk"] and quick["risk_usd"] == full["risk_usd"]
        assert quick["p_pass_dp"] == pytest.approx(full["p_pass_dp"])
