"""Prop Challenge Simulator (Systems 04 + 06; MyFundedPerps integration).

Monte Carlo of an evaluation under a rule profile. Each path trades day by day; after
every trade the engine checks the static/trailing drawdown floor and the daily loss
floor, then the profit target. Outputs are **simulated** probabilities with Wilson
intervals — they depend entirely on the assumed per-trade outcome model.

Trade outcome models (per trade, in R = multiples of the amount risked):
* ``parametric`` — win with probability p and gain ``reward_risk`` R, else lose 1 R;
* ``empirical``  — resample the user's historical R-multiples (i.i.d. bootstrap).

Costs: each trade pays 2 fills × commission × notional, with notional = risk / stop distance, plus the
holding cost swap_rate_per_day × notional × hold_hours / 24.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from nexus.core.bars import FloatArray
from nexus.core.errors import ValidationFailed
from nexus.risk.metrics import wilson_interval
from nexus.risk.rules import RuleParams


@dataclass(frozen=True)
class TradeModel:
    kind: str  # parametric | empirical
    win_rate: float = 0.5
    reward_risk: float = 1.0
    r_multiples: tuple[float, ...] = ()
    trades_per_day: float = 3.0
    poisson_trades: bool = True
    stop_distance_pct: float = 0.01
    hold_hours: float = 0.0  # average holding time, for the swap (holding) cost

    def validate(self) -> None:
        if self.kind == "parametric":
            if not 0 < self.win_rate < 1 or self.reward_risk <= 0:
                raise ValidationFailed("parametric model needs 0 < win_rate < 1 and reward_risk > 0")
        elif self.kind == "empirical":
            if len(self.r_multiples) < 20:
                raise ValidationFailed("empirical model needs at least 20 historical R-multiples")
        else:
            raise ValidationFailed("model kind must be 'parametric' or 'empirical'")
        if not 0 <= self.hold_hours <= 24 * 365:
            raise ValidationFailed("hold_hours must be in [0, 8760]")
        if not 0 < self.trades_per_day <= 100 or not 0 < self.stop_distance_pct < 1:
            raise ValidationFailed("trades_per_day must be in (0, 100] and stop_distance_pct in (0, 1)")


@dataclass(frozen=True)
class RiskLevelOutcome:
    risk_per_trade: float
    n_paths: int
    p_pass: float
    p_pass_ci: tuple[float, float]
    p_fail_daily: float
    p_fail_drawdown: float
    p_unresolved: float
    median_days_to_pass: float | None
    p90_days_to_pass: float | None
    mean_trades: float
    mean_fees: float
    expected_r_per_trade: float


def _draw_r(model: TradeModel, rng: np.random.Generator, n: int) -> FloatArray:
    if model.kind == "parametric":
        win = rng.random(n) < model.win_rate
        out: FloatArray = np.where(win, model.reward_risk, -1.0)
        return out
    arr = np.asarray(model.r_multiples, dtype=np.float64)
    drawn: FloatArray = arr[rng.integers(0, len(arr), n)]
    return drawn


@dataclass(frozen=True)
class PathOutcomes:
    """Per-path results of one batched run (0 unresolved, 1 pass, 2 daily-loss fail, 3 drawdown fail)."""

    outcome: np.ndarray
    days_to_pass: FloatArray
    trades: FloatArray
    fees: FloatArray


def fee_per_trade(params: RuleParams, risk_amt: float, stop_distance_pct: float, hold_hours: float) -> float:
    """Commission for two fills plus swap for the holding time, on notional = risk / stop distance."""
    notional = risk_amt / stop_distance_pct
    return 2 * params.commission_rate_per_fill * notional + params.swap_rate_per_day * notional * hold_hours / 24


def run_paths(
    params: RuleParams,
    *,
    n_paths: int,
    risk_amt: float,
    fee: float,
    max_days: int,
    draw_k: Callable[[], np.ndarray],
    draw_r: Callable[[], FloatArray],
) -> PathOutcomes:
    """Day-by-day evaluation of ``n_paths`` accounts.

    ``draw_k()`` returns the number of trades each path takes today and ``draw_r()`` one R outcome per path.
    Callers control the random stream through these two functions, so several outcome models can share the
    same draws (common random numbers).
    """
    size = params.account_size
    # Thresholds are rounded to cents: 100 000 × 1.1 is 110 000.00000000001 in binary floating point,
    # which would otherwise make "exactly reaching the target" fail.
    target = round(size * (1 + params.profit_target_pct), 2) if params.profit_target_pct else math.inf
    dd_amt = round(size * params.max_drawdown_pct, 2)
    daily_amt = round(size * params.daily_loss_pct, 2) if params.daily_loss_pct else math.inf

    eq = np.full(n_paths, size)
    hwm = np.full(n_paths, size)
    alive = np.ones(n_paths, dtype=bool)
    outcome = np.zeros(n_paths, dtype=np.int8)
    days_to_pass = np.full(n_paths, np.nan)
    trades = np.zeros(n_paths)
    fees = np.zeros(n_paths)
    floor_today = np.full(n_paths, size - dd_amt)
    for day in range(1, max_days + 1):
        if not alive.any():
            break
        day_start = eq.copy()
        if params.drawdown_type == "trailing_eod":
            floor_today = np.minimum(hwm - dd_amt, size) if params.trailing_locks_at_start else hwm - dd_amt
        k = draw_k()
        for j in range(int(k.max()) if len(k) else 0):
            active = alive & (k > j)
            if not active.any():
                break
            r = draw_r()
            pnl = np.where(active, r * risk_amt - fee, 0.0)
            eq = eq + pnl
            trades += active
            fees += np.where(active, fee, 0.0)
            if params.drawdown_type == "static":
                floor = np.full(n_paths, size - dd_amt)
            elif params.drawdown_type == "trailing_intraday":
                hwm = np.maximum(hwm, eq)
                floor = hwm - dd_amt
                if params.trailing_locks_at_start:
                    floor = np.minimum(floor, size)
            else:
                floor = floor_today
            dd_hit = active & (eq <= floor)
            daily_hit = active & ~dd_hit & (eq <= day_start - daily_amt)
            outcome[dd_hit] = 3
            outcome[daily_hit] = 2
            alive &= ~(dd_hit | daily_hit)
            passed = alive & (eq >= target) & (day >= params.min_trading_days)
            outcome[passed] = 1
            days_to_pass[passed] = day
            alive &= ~passed
        if params.drawdown_type == "trailing_eod":
            hwm = np.maximum(hwm, eq)
        if params.time_limit_days is not None and day >= params.time_limit_days:
            break
    return PathOutcomes(outcome=outcome, days_to_pass=days_to_pass, trades=trades, fees=fees)


def max_trades_per_day(model: TradeModel) -> int:
    return int(max(1, math.ceil(model.trades_per_day * 4))) if model.poisson_trades else int(model.trades_per_day)


def simulate_level(
    params: RuleParams, model: TradeModel, risk_per_trade: float, *, n_paths: int, max_days: int, seed: int
) -> RiskLevelOutcome:
    if not 0 < risk_per_trade < 0.5:
        raise ValidationFailed("risk_per_trade must be in (0, 0.5)")
    rng = np.random.Generator(np.random.PCG64(seed))
    risk_amt = params.account_size * risk_per_trade  # fixed-dollar risk, the usual prop-firm practice
    fee = fee_per_trade(params, risk_amt, model.stop_distance_pct, model.hold_hours)
    max_k = max_trades_per_day(model)

    def draw_k() -> np.ndarray:
        if model.poisson_trades:
            return np.minimum(rng.poisson(model.trades_per_day, n_paths), max_k)
        return np.full(n_paths, int(model.trades_per_day))

    res = run_paths(
        params,
        n_paths=n_paths,
        risk_amt=risk_amt,
        fee=fee,
        max_days=max_days,
        draw_k=draw_k,
        draw_r=lambda: _draw_r(model, rng, n_paths),
    )
    outcome = res.outcome
    n = n_paths
    n_pass = int((outcome == 1).sum())
    d = res.days_to_pass[outcome == 1]
    exp_r = (
        model.win_rate * model.reward_risk - (1 - model.win_rate)
        if model.kind == "parametric"
        else float(np.mean(model.r_multiples))
    )
    return RiskLevelOutcome(
        risk_per_trade=risk_per_trade,
        n_paths=n,
        p_pass=n_pass / n,
        p_pass_ci=wilson_interval(n_pass, n),
        p_fail_daily=float((outcome == 2).mean()),
        p_fail_drawdown=float((outcome == 3).mean()),
        p_unresolved=float((outcome == 0).mean()),
        median_days_to_pass=float(np.median(d)) if len(d) else None,
        p90_days_to_pass=float(np.quantile(d, 0.9)) if len(d) else None,
        mean_trades=float(res.trades.mean()),
        mean_fees=float(res.fees.mean()),
        expected_r_per_trade=exp_r - fee / risk_amt,
    )


def simulate_challenge(
    params: RuleParams,
    model: TradeModel,
    risk_grid: list[float],
    *,
    n_paths: int = 5000,
    max_days: int = 120,
    seed: int = 0,
) -> list[RiskLevelOutcome]:
    model.validate()
    if not risk_grid or len(risk_grid) > 40:
        raise ValidationFailed("risk_grid must contain 1–40 values")
    # common random numbers across risk levels: identical seed per level makes comparisons less noisy
    return [
        simulate_level(params, model, float(rk), n_paths=n_paths, max_days=max_days, seed=seed)
        for rk in sorted(set(risk_grid))
    ]
