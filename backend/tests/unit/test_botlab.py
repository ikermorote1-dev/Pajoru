from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from nexus.botlab import engine
from nexus.core.bars import Bars
from nexus.core.errors import ValidationFailed

H = 3_600_000


def bars_from(o: list[float], h: list[float], lo: list[float], c: list[float]) -> Bars:
    n = len(c)
    return Bars(
        ts=np.arange(n, dtype=np.int64) * H,
        open=np.array(o, float),
        high=np.array(h, float),
        low=np.array(lo, float),
        close=np.array(c, float),
        volume=np.ones(n),
    )


def random_walk(n: int, seed: int) -> Bars:
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[c[0], c[:-1]]
    spread = np.abs(rng.normal(0, 0.004, n)) * c
    return bars_from(list(o), list(np.maximum(o, c) + spread), list(np.minimum(o, c) - spread), list(c))


NO_COSTS = engine.Costs(0.0, 0.0, 0.0, 0.0)


class TestSignals:
    @settings(max_examples=25, deadline=None)
    @given(cut=st.integers(min_value=80, max_value=599), kind=st.sampled_from(sorted(engine.STRATEGIES)))
    def test_signals_never_use_future_bars(self, cut: int, kind: str) -> None:
        b = random_walk(600, 7)
        p = {k: v[0] for k, v in engine.STRATEGIES[kind]["params"].items()}
        full = engine.signals(kind, b, p)
        part = engine.signals(kind, b.take(np.arange(cut)), p)
        assert np.array_equal(full[:cut], part)

    def test_grid_drops_impossible_combinations_and_rejects_unknown_parameters(self) -> None:
        combos = engine.expand_grid("ema_cross", {"fast": [10, 50, 100], "slow": [50, 100]})
        assert all(p["fast"] < p["slow"] for p in combos) and len(combos) == 3
        with pytest.raises(ValidationFailed):
            engine.expand_grid("ema_cross", {"speed": [1]})
        with pytest.raises(ValidationFailed):
            engine.expand_grid("breakout", {"lookback": list(range(2, 60))})  # > 36 combinations


class TestExecution:
    def _trade(
        self,
        o: list[float],
        h: list[float],
        lo: list[float],
        c: list[float],
        side: int = 1,
        costs: engine.Costs = NO_COSTS,
    ) -> engine.Trade:
        b = bars_from(o, h, lo, c)
        sig = np.zeros(len(c), dtype=np.int64)
        sig[2] = side
        exits = engine.Exits(stop_atr=1.0, target_r=2.0, atr_period=2)
        (t,) = engine.backtest_market("X", b, sig, exits, costs)
        return t

    def _last(self, o: float, h: float, lo: float, c: float, **kw: object) -> engine.Trade:
        # bars 0-2 have true range 2 -> ATR(2) = 2 at the signal bar; entry at bar 3's open = 100
        return self._trade(
            [100.0, 100.0, 100.0, 100.0, o],
            [101.0, 101.0, 101.0, 100.5, h],
            [99.0, 99.0, 99.0, 99.5, lo],
            [100.0, 100.0, 100.0, 100.0, c],
            **kw,  # type: ignore[arg-type]
        )

    def test_entry_is_the_next_open_and_target_pays_target_r(self) -> None:
        t = self._last(101, 104.5, 100.5, 104)
        assert t.entry == 100 and t.exit_reason == "target" and t.exit == 104 and t.r == pytest.approx(2.0)

    def test_a_bar_touching_stop_and_target_counts_as_a_stop(self) -> None:
        t = self._last(100, 105, 97, 104)
        assert t.exit_reason == "stop" and t.r == pytest.approx(-1.0)

    def test_a_gap_through_the_stop_fills_at_the_open(self) -> None:
        t = self._last(95, 96, 94, 95)
        assert t.exit == 95 and t.r == pytest.approx(-2.5)

    def test_costs_are_charged_exactly(self) -> None:
        costs = engine.Costs(
            commission_per_fill=0.001, entry_slippage_bps=0.0, stop_slippage_bps=0.0, swap_per_day=0.024
        )
        t = self._last(101, 104.5, 100.5, 104, costs=costs)
        hours = 1  # entry bar to exit bar is one hourly step
        expected_net = 4.0 - 0.001 * (100 + 104) - 0.024 / 24 * hours * 100
        assert t.gross_r == pytest.approx(2.0) and t.r == pytest.approx(expected_net / 2.0)

    def test_short_side_mirrors_long(self) -> None:
        t = self._last(99, 99.5, 95.5, 96, side=-1)
        assert t.exit_reason == "target" and t.r == pytest.approx(2.0)


class TestSelection:
    def test_choice_depends_on_the_training_period_only(self) -> None:
        a, b = random_walk(3000, 1), random_walk(3000, 2)
        grid = {"fast": [5, 10, 20], "slow": [40, 80]}
        out = engine.run({"A": a, "B": b}, "ema_cross", grid, engine.Exits(), NO_COSTS, train_frac=0.5)
        # rewrite everything after the split: the choice must not change
        cut = int(np.searchsorted(a.ts, out["split_ts"]))
        noisy = random_walk(3000, 99)
        a2 = Bars(
            ts=a.ts,
            open=np.r_[a.open[:cut], noisy.open[cut:] * a.close[cut - 1] / noisy.close[cut - 1]],
            high=np.r_[a.high[:cut], noisy.high[cut:] * a.close[cut - 1] / noisy.close[cut - 1]],
            low=np.r_[a.low[:cut], noisy.low[cut:] * a.close[cut - 1] / noisy.close[cut - 1]],
            close=np.r_[a.close[:cut], noisy.close[cut:] * a.close[cut - 1] / noisy.close[cut - 1]],
            volume=a.volume,
        )
        out2 = engine.run({"A": a2, "B": b}, "ema_cross", grid, engine.Exits(), NO_COSTS, train_frac=0.5)
        assert out2["chosen"] == out["chosen"] and out2["train"]["trades"] >= out["train"]["trades"] - 5
        assert out["combinations"] == 6 and out["deflated_sharpe_train"] is not None

    def test_noise_does_not_produce_an_edge_verdict(self) -> None:
        data = {f"M{k}": random_walk(4000, 10 + k) for k in range(4)}
        out = engine.run(data, "breakout", {"lookback": [10, 20, 40]}, engine.Exits(), engine.Costs(), train_frac=0.6)
        assert out["verdict"]["code"] in ("no_edge", "inconclusive")

    def test_verdict_thresholds(self) -> None:
        assert engine.verdict({"trades": 10, "mean_r": 1.0, "ci95": [0.5, 1.5]})["code"] == "too_few_trades"
        assert engine.verdict({"trades": 100, "mean_r": 0.2, "ci95": [0.05, 0.4]})["code"] == "edge_survived"
        assert engine.verdict({"trades": 100, "mean_r": 0.1, "ci95": [-0.05, 0.3]})["code"] == "inconclusive"
        assert engine.verdict({"trades": 100, "mean_r": -0.1, "ci95": [-0.3, 0.1]})["code"] == "no_edge"


RULES = {"account_size": 100_000, "profit_target_pct": 0.08, "max_drawdown_pct": 0.06, "daily_loss_pct": 0.04}


class TestChallengeRuns:
    def _trades(self, r: float, n: int = 400) -> list[engine.Trade]:
        return [engine.Trade(f"M{k % 3}", 1, k * 6 * H, k * 6 * H + 5 * H, 100, 100, 1, r, r, "stop") for k in range(n)]

    def test_losing_trades_stall_behind_the_reserve_instead_of_failing(self) -> None:
        out = engine.challenge_runs(
            self._trades(-1.0),
            RULES,
            risk_pct=0.25,
            max_positions=8,
            reserve_frac=0.4,
            start_ms=0,
            end_ms=400 * 6 * H,
        )
        assert out["starts"] >= 1 and out["stalled"] == out["starts"] and out["fail_daily"] == out["fail_drawdown"] == 0

    def test_without_a_reserve_losses_breach_a_floor(self) -> None:
        out = engine.challenge_runs(
            self._trades(-1.0),
            RULES,
            risk_pct=1.0,
            max_positions=8,
            reserve_frac=0.0,
            start_ms=0,
            end_ms=400 * 6 * H,
        )
        assert out["fail_daily"] + out["fail_drawdown"] + out["stalled"] == out["starts"]

    def test_winning_trades_pass(self) -> None:
        out = engine.challenge_runs(
            self._trades(1.0),
            RULES,
            risk_pct=0.5,
            max_positions=8,
            reserve_frac=0.4,
            start_ms=0,
            end_ms=400 * 6 * H,
        )
        assert out["pass"] == out["starts"]
