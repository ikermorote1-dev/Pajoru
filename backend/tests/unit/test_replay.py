from __future__ import annotations

import pytest

from nexus.core.errors import ValidationFailed
from nexus.risk.mfp_history import RoundTrip
from nexus.risk.replay import replay
from nexus.risk.rules import RuleParams

START = 100_000.0
HOUR = 3_600_000
DAY0 = 1_764_000_000_000  # a fixed timestamp; days below are 24 h apart


def rules() -> RuleParams:
    return RuleParams(
        account_size=START,
        profit_target_pct=0.10,
        max_drawdown_pct=0.06,
        drawdown_type="static",
        daily_loss_pct=0.03,
        daily_reset_timezone="America/New_York",
        daily_reset_hour=0,
        min_trading_days=0,
        time_limit_days=None,
    )


def trade(i: int, r: float, risk_usd: float = 1_000.0, per_day: int = 2) -> RoundTrip:
    """Trade i opens and closes on day i // per_day, one after the other, with a result of r times risk_usd."""
    opened = DAY0 + (i // per_day) * 24 * HOUR + (i % per_day) * 2 * HOUR
    t = RoundTrip("BTC", "long", opened, opened + HOUR, 100.0, 1.0, realized_pnl=r * risk_usd)
    t.r = r
    return t


def run(trades: list[RoundTrip], **kw: float) -> dict:
    return replay(trades, rules(), starting_balance=START, win_rate=0.42, payoff=1.8, **kw).value  # type: ignore[arg-type]


def test_decisions_never_depend_on_later_trades() -> None:
    a = [trade(i, r) for i, r in enumerate([1.8, -1, -1, 1.8, -1, 1.8, -1, -1, 1.8, 1.8, -1, -1])]
    b = a[:6] + [trade(i, 5.0) for i in range(6, 12)]  # the future is very different
    ra, rb = run(a)["trades"], run(b)["trades"]
    for x, y in zip(ra[:6], rb[:6], strict=True):
        assert x["policy_risk"] == y["policy_risk"] and x["edge_estimate_r"] == y["edge_estimate_r"]
        assert x["policy_equity_rel"] == y["policy_equity_rel"]


def test_same_trades_resized_and_actual_path_from_the_trades_own_pnl() -> None:
    trades = [trade(i, r) for i, r in enumerate([1.8, -1.0, 1.8])]
    v = run(trades)
    assert v["actual"]["equity_usd"] == pytest.approx(1_800 - 1_000 + 1_800)
    x = 0.0
    for row, t in zip(v["trades"], trades, strict=True):
        assert row["actual_risk"] == pytest.approx(0.01)
        x += row["policy_risk"] * t.r
        assert row["policy_equity_rel"] == pytest.approx(x)


def test_stops_risking_once_the_trades_so_far_lose_after_costs() -> None:
    trades = [trade(i, -1.0) for i in range(10)]
    rows = run(trades)["trades"]
    stopped = [r for r in rows if r["policy_reason"] == "stop: losing edge"]
    assert stopped and all(r["policy_risk"] == 0 and r["edge_estimate_r"] <= 0 for r in stopped)
    first = stopped[0]["n"]
    assert all(r["policy_reason"] == "stop: losing edge" for r in rows[first - 1 :])


def test_breaches_and_passes_are_found_at_the_trade_that_crossed() -> None:
    # 3 % lost in one day is the daily limit: the third 1 % loss of the day breaches it
    losing_day = [trade(i, -1.0, per_day=5) for i in range(5)]
    v = run(losing_day)
    assert v["actual"]["status"] == "breached_daily" and v["actual"]["ended_at_trade"] == 3
    # ten 1 % wins on separate days reach the 10 % target
    winning = [trade(i, 1.0, per_day=1) for i in range(12)]
    assert run(winning)["actual"]["status"] == "passed"
    assert run(winning)["actual"]["ended_at_trade"] == 10


def test_refuses_what_it_cannot_replay() -> None:
    with pytest.raises(ValidationFailed):
        run([])
    no_r = [trade(i, 1.0) for i in range(4)]
    for t in no_r:
        t.r = None
    with pytest.raises(ValidationFailed):
        run(no_r)
