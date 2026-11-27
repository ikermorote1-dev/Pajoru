"""Acceptance C-4: leakage, execution timing, statistics calibration, PBO, walk-forward isolation."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from nexus.core.bars import Bars
from nexus.data.providers.synthetic import generate_market
from nexus.quant.backtest import CostModel, align_funding, run_backtest
from nexus.quant.signals import REGISTRY, get_signal, leakage_audit
from nexus.quant.stats import (
    benjamini_hochberg,
    bootstrap_sharpe_ci,
    deflated_sharpe,
    expected_max_sharpe,
    pbo_cscv,
    psr,
    psr_of,
    sharpe,
)
from nexus.quant.walkforward import expand_grid, walk_forward

H = 3_600_000
BARS = generate_market(7).bars["SYN-BTC"].take(np.arange(3000))
FUNDING = np.where(np.arange(3000) % 8 == 0, 0.0001, np.nan)


def _random_bars(n: int, seed: int) -> Bars:
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.standard_normal(n) * 0.01))
    o = np.r_[100.0, c[:-1]]
    return Bars(
        ts=np.arange(n, dtype=np.int64) * H,
        open=o,
        high=np.maximum(o, c) * 1.002,
        low=np.minimum(o, c) * 0.998,
        close=c,
        volume=np.ones(n),
    )


class TestLeakage:
    @pytest.mark.parametrize("name", sorted(REGISTRY))
    def test_every_registered_signal_is_truncation_invariant(self, name: str) -> None:
        spec = REGISTRY[name]
        report = leakage_audit(spec, BARS, {}, funding=FUNDING if spec.needs_funding else None, cuts=15)
        assert report["passed"], report

    @settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(cut=st.integers(min_value=50, max_value=2999), seed=st.integers(0, 10))
    def test_property_truncation_invariance(self, cut: int, seed: int) -> None:
        bars = _random_bars(3000, seed)
        for name in ("ma_crossover", "tsmom", "donchian", "zscore_reversion", "vol_target_trend"):
            spec = get_signal(name)
            full = spec.compute(bars, {})
            part = spec.compute(bars.take(np.arange(cut + 1)), {})
            assert np.array_equal(part, full[: cut + 1]), name

    def test_audit_catches_a_leaky_signal(self) -> None:
        from nexus.quant.signals import Param, SignalSpec

        def peek(b: Bars, k: int) -> np.ndarray:  # uses the next bar's close: leakage
            nxt = np.r_[b.close[1:], b.close[-1]]
            return np.sign(nxt - b.close)

        leaky = SignalSpec("leaky", "test", "uses the future", (Param("k", "int", 1, 1, 2, ""),), peek)
        assert not leakage_audit(leaky, BARS, {})["passed"]


class TestBacktest:
    def test_perfect_foresight_signal_is_shifted(self) -> None:
        """A signal equal to the sign of the *current* bar return earns nothing extra when executed next bar."""
        bars = _random_bars(5000, 1)
        r = np.r_[0.0, np.diff(np.log(bars.close))]
        same_bar = np.sign(r)  # known only at the close of bar t
        res = run_backtest(bars, same_bar, CostModel(0, 0, False), 8760)
        # it is applied to bar t+1, where it has no predictive power on a random walk
        assert abs(res.metrics["sharpe"]) < 1.0
        # a signal that peeks one bar ahead would be absurdly profitable — proving the shift matters
        peek = np.r_[np.sign(r[1:]), 0.0]
        assert run_backtest(bars, peek, CostModel(0, 0, False), 8760).metrics["sharpe"] > 20

    def test_costs_and_funding_accounting(self) -> None:
        bars = _random_bars(100, 2)
        sig = np.ones(100)
        res = run_backtest(bars, sig, CostModel(0.0005, 5.0, True), 8760, np.full(100, 0.0001))
        assert res.costs.sum() == pytest.approx(0.0005 + 5e-4)  # one entry of 1 unit
        assert res.funding.sum() == pytest.approx(-0.0001 * 99)  # long pays positive funding while held
        assert res.net.sum() == pytest.approx(res.gross.sum() - res.costs.sum() + res.funding.sum())

    def test_align_funding(self) -> None:
        bars = _random_bars(10, 0)
        f = align_funding(bars, np.array([0, 3 * H + 5, 20 * H]), np.array([0.1, 0.2, 0.3]))
        assert f[0] == 0.1 and f[3] == 0.2 and f.sum() == pytest.approx(0.3)


class TestStatistics:
    def test_psr_normal_case_identity(self) -> None:
        assert psr(0.1, 101, 0.0, 3.0) == pytest.approx(
            0.5 * (1 + math.erf(0.1 * 10 / math.sqrt(1 + 0.5 * 0.01) / math.sqrt(2))), rel=1e-9
        )

    def test_psr_is_calibrated_under_the_null(self) -> None:
        rng = np.random.default_rng(0)
        vals = [psr_of(rng.standard_normal(500) * 0.01) for _ in range(800)]
        frac = np.mean(np.array(vals) > 0.95)
        assert 0.02 < frac < 0.09  # nominal 5 %

    def test_dsr_deflates_the_best_of_many_noise_strategies(self) -> None:
        rng = np.random.default_rng(1)
        false_positive_psr = 0
        false_positive_dsr = 0
        for _ in range(60):
            M = rng.standard_normal((500, 50)) * 0.01
            best = M[:, int(np.argmax([sharpe(M[:, j]) for j in range(50)]))]
            d = deflated_sharpe(best, n_trials=50)
            false_positive_psr += d["psr_vs_zero"] > 0.95
            false_positive_dsr += d["dsr"] > 0.95
        assert false_positive_psr > 30  # selection makes naive PSR look significant
        assert false_positive_dsr <= 6  # DSR corrects it

    def test_expected_max_sharpe_grows_with_trials(self) -> None:
        assert expected_max_sharpe(0.01, 1) == 0
        assert expected_max_sharpe(0.01, 100) > expected_max_sharpe(0.01, 10) > 0

    def test_pbo_noise_is_about_one_half(self) -> None:
        """PBO of a single noise matrix varies a lot (σ ≈ 0.15); its expectation is ≈ 0.5."""
        vals = [
            pbo_cscv(np.random.default_rng(s).standard_normal((1600, 40)) * 0.01, 16, max_combinations=600).pbo
            for s in range(12)
        ]
        assert 0.35 <= float(np.mean(vals)) <= 0.6

    def test_pbo_low_for_genuine_edge(self) -> None:
        rng = np.random.default_rng(3)
        M = rng.standard_normal((3200, 20)) * 0.01
        M[:, 7] += 0.004  # one configuration has a persistent edge
        assert pbo_cscv(M, 16, max_combinations=2000).pbo < 0.1

    def test_bootstrap_ci_and_bh(self) -> None:
        r = np.random.default_rng(4).normal(0.001, 0.01, 2000)
        lo, hi = bootstrap_sharpe_ci(r, n_boot=200)
        assert lo < sharpe(r) < hi
        assert benjamini_hochberg([0.001, 0.2, 0.03, 0.8]) == [True, False, False, False]


class TestWalkForward:
    def test_selection_never_sees_test_data(self) -> None:
        spec = get_signal("ma_crossover")
        grid = expand_grid({"fast": [12, 24, 48], "slow": [96, 168]}, spec)
        res = walk_forward(BARS, spec, grid, CostModel(), 8760, train_bars=1000, test_bars=400)
        assert len(res.folds) == 5
        for f in res.folds:
            assert f.selection_data_end < f.test_start
            assert f.train_end < f.test_start
        assert len(res.oos_net) == 5 * 400
        assert res.trials == len(grid) * 5
        assert 0 <= res.dsr["dsr"] <= 1

    def test_grid_filters_invalid_combinations(self) -> None:
        grid = expand_grid({"fast": [10, 200], "slow": [100]}, get_signal("ma_crossover"))
        assert grid == [{"fast": 10, "slow": 100}]
