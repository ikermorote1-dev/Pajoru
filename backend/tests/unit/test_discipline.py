from __future__ import annotations

import pytest

from nexus.risk.discipline import MIN_GROUP, discipline
from nexus.risk.mfp_history import RoundTrip

MIN = 60_000
T0 = 1_764_000_000_000


def t(open_min: float, close_min: float, r: float, risk: float = 100.0) -> RoundTrip:
    x = RoundTrip("BTC", "long", int(T0 + open_min * MIN), int(T0 + close_min * MIN), 100.0, 1.0, realized_pnl=r * risk)
    x.r = r
    return x


def test_streaks_follow_the_order_of_closing() -> None:
    trades = [t(0, 1, -1), t(2, 3, -1), t(4, 5, -1), t(6, 7, 2), t(8, 9, 2), t(10, 11, -1)]
    d = discipline(list(reversed(trades)))
    assert d["streaks"] == {"longest_losing": 3, "longest_winning": 2}


def test_quick_reentries_after_a_loss_are_found_and_compared() -> None:
    trades = []
    clock = 0.0
    for _ in range(MIN_GROUP):
        trades.append(t(clock, clock + 10, -1))  # a loss
        trades.append(t(clock + 15, clock + 25, -1.5))  # back in 5 minutes later: quick re-entry, loses more
        trades.append(t(clock + 300, clock + 310, 1.5))  # hours later, after a loss but not quick
        clock += 600
    d = discipline(trades)["quick_reentry"]
    assert d["count"] == MIN_GROUP
    assert d["mean_r"] == pytest.approx(-1.5)
    assert d["verdict"] == "worse" and d["gap_r"] < 0


def test_sizing_up_after_losses_shows_in_the_ratio() -> None:
    trades = []
    clock = 0.0
    for _ in range(MIN_GROUP + 1):
        trades.append(t(clock, clock + 10, -1, risk=100))
        trades.append(t(clock + 60, clock + 70, 1, risk=300))  # after a loss: 3x the risk
        trades.append(t(clock + 120, clock + 130, -1, risk=100))  # after a win: normal risk
        clock += 600
    d = discipline(trades)["after_loss"]
    assert d["size_ratio"] == pytest.approx(3.0)


def test_small_groups_are_not_judged() -> None:
    d = discipline([t(0, 1, -1), t(2, 3, 1), t(4, 5, -1)])
    assert d["quick_reentry"]["verdict"] == "too_few" and d["after_loss"]["size_ratio"] is None
