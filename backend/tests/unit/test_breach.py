"""Breach engine: known answers (reflection principle), the in-minute correction, stops, hedges, common random
numbers, contributions and the size solver."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.stats import norm

from nexus.core.errors import ValidationFailed
from nexus.risk.breach import Account, History, Model, OpenPosition, contributions, max_size, simulate

SIG = 0.0008


def _hist(k: int = 1, rho: float = 0.0, n: int = 20_000, seed: int = 0) -> History:
    rng = np.random.default_rng(seed)
    cov = SIG**2 * (np.full((k, k), rho) + (1 - rho) * np.eye(k))
    r = rng.multivariate_normal(np.zeros(k), cov, n)
    return History.from_returns([f"M{i}" for i in range(k)], r, halflife_min=1e9)


ACCT = Account(equity=100_000, daily_floor=98_000, drawdown_floor=94_000, minutes=600)


def test_matches_the_reflection_principle_only_with_the_in_minute_correction() -> None:
    h = _hist()
    pos = [OpenPosition("M0", 1, 1000.0, 100.0)]
    b = -math.log(1 - 2000 / (1000 * 100))
    exact = 2 * norm.cdf(-b / (math.sqrt(h.s2_next[0]) * math.sqrt(600)))
    with_bridge = simulate(h, pos, ACCT, Model(n_paths=20_000, gaussian=True, seed=3))
    without = simulate(h, pos, ACCT, Model(n_paths=20_000, gaussian=True, bridge=False, seed=3))
    assert abs(with_bridge["p_breach"] - exact) < 3 * with_bridge["se"] + 0.002
    assert exact - without["p_breach"] > 3 * without["se"]  # minute-end checks alone miss touches


def test_a_stop_above_the_floor_removes_the_breach() -> None:
    h = _hist()
    res = simulate(h, [OpenPosition("M0", 1, 1000.0, 100.0, stop=99.0)], ACCT, Model(n_paths=4000, seed=1))
    assert res["p_breach"] == 0.0 and res["positions"][0]["p_stop"] > 0.3
    fill = 99.0 * 0.9995  # the stop less 5 bps of slippage, as in the simulation
    assert res["positions"][0]["loss_at_stop"] == pytest.approx(1000 * (100.0 - fill) + 0.0003 * 1000 * fill)


def test_a_perfect_hedge_cannot_breach_and_correlated_longs_add_up() -> None:
    h = _hist(k=2, rho=0.999)
    hedge = [OpenPosition("M0", 1, 1000.0, 100.0), OpenPosition("M1", -1, 1000.0, 100.0)]
    assert simulate(h, hedge, ACCT, Model(n_paths=4000, seed=2))["p_breach"] < 0.01
    two = simulate(
        h, [OpenPosition("M0", 1, 500.0, 100.0), OpenPosition("M1", 1, 500.0, 100.0)], ACCT, Model(n_paths=8000, seed=2)
    )
    one = simulate(h, [OpenPosition("M0", 1, 1000.0, 100.0)], ACCT, Model(n_paths=8000, seed=2))
    assert abs(two["p_breach"] - one["p_breach"]) < 0.03


def test_common_random_numbers_and_contributions() -> None:
    h = _hist(k=3, rho=0.3)
    pos = [
        OpenPosition("M0", 1, 600.0, 100.0),
        OpenPosition("M1", -1, 600.0, 100.0, stop=101.5),
        OpenPosition("M2", 1, 300.0, 100.0),
    ]
    m = Model(n_paths=3000, seed=5)
    a, b = simulate(h, pos, ACCT, m), simulate(h, pos, ACCT, m)
    assert a["p_breach"] == b["p_breach"]
    c = contributions(h, pos, ACCT, m)
    assert len(c) == 3 and c[0] > 0 and max(c) == c[0]  # the largest unprotected position drives the risk


def test_size_solver_finds_the_largest_size_under_the_target() -> None:
    h = _hist()
    cand = OpenPosition("M0", 1, 1.0, 100.0)
    m = Model(n_paths=3000, seed=7)
    out = max_size(h, [], cand, ACCT, m, target=0.05)
    assert out["p_breach"] <= 0.05 and out["size"] > 0
    above = simulate(h, [OpenPosition("M0", 1, out["size"] * 1.15, 100.0)], ACCT, m)["p_breach"]
    assert above > 0.05


def test_edges_and_validation() -> None:
    h = _hist()
    gone = Account(equity=97_000, daily_floor=98_000, drawdown_floor=94_000, minutes=60)
    assert simulate(h, [OpenPosition("M0", 1, 1.0, 100.0)], gone, Model())["p_breach"] == 1.0
    assert simulate(h, [], ACCT, Model())["p_breach"] == 0.0
    floor_dd = Account(equity=100_000, daily_floor=95_000, drawdown_floor=97_000, minutes=60)
    assert simulate(h, [], floor_dd, Model())["binding"] == "drawdown"
    with pytest.raises(ValidationFailed):
        OpenPosition("M0", 1, 1.0, 100.0, stop=101.0).validate()
    with pytest.raises(ValidationFailed):
        OpenPosition("M0", -1, 1.0, 100.0, take=101.0).validate()
    with pytest.raises(ValidationFailed):
        simulate(h, [OpenPosition("NOPE", 1, 1.0, 100.0)], ACCT, Model())


def test_history_alignment_drops_gaps() -> None:
    ts = np.arange(0, 400 * 60_000, 60_000, dtype=np.int64)
    c = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 1e-3, len(ts))))
    ts2 = np.delete(ts, [100, 101])
    h = History.from_closes({"A": (ts, c), "B": (ts2, np.delete(c, [100, 101]))})
    assert h.meta["gaps_dropped"] == 1 and h.z.shape == (len(ts2) - 2, 2)
    assert h.corr[0, 1] == pytest.approx(1.0)
