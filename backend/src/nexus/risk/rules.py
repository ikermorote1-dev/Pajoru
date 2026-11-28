"""Prop-firm rule engine (System 06).

Evaluates an account history (equity observations and optional fills) against a
parameterised rule profile and reports breaches, pass/fail status and the
**distance to breach** of every active limit at the last observation.

Supported rules
---------------
* profit target (fraction of account size)
* maximum drawdown: ``static`` (floor = size·(1−dd)), ``trailing_intraday`` (floor follows the
  equity high-water mark), ``trailing_eod`` (high-water mark taken at daily closes); trailing
  floors can lock at the starting balance
* daily loss limit relative to the start-of-day balance, with a configurable reset time zone/hour
* minimum trading days, calendar time limit, consistency rule (best day ≤ share of total profit)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel, Field, model_validator

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import InsufficientData


class RuleParams(BaseModel):
    account_size: float = Field(gt=0)
    profit_target_pct: float | None = Field(default=None, gt=0, lt=10)
    max_drawdown_pct: float = Field(gt=0, lt=1)
    drawdown_type: str = Field(default="static", pattern="^(static|trailing_intraday|trailing_eod)$")
    trailing_locks_at_start: bool = True
    daily_loss_pct: float | None = Field(default=None, gt=0, lt=1)
    daily_reset_timezone: str = "UTC"
    daily_reset_hour: int = Field(default=0, ge=0, le=23)
    min_trading_days: int = Field(default=0, ge=0)
    time_limit_days: int | None = Field(default=None, ge=1)
    consistency_max_day_share: float | None = Field(default=None, gt=0, le=1)
    commission_rate_per_fill: float = Field(default=0.0, ge=0, lt=0.01)
    swap_rate_per_day: float = Field(default=0.0, ge=0, lt=0.01, description="holding cost per day, share of notional")

    @model_validator(mode="after")
    def _check_tz(self) -> RuleParams:
        ZoneInfo(self.daily_reset_timezone)
        return self


@dataclass(frozen=True)
class Breach:
    rule: str
    ts: int
    value: float
    limit: float
    message: str


@dataclass
class Evaluation:
    status: str  # passed | failed | active
    breaches: list[Breach]
    passed_at: int | None
    target_equity: float | None
    progress_to_target: float | None
    trading_days: int
    distance: dict[str, float | None]
    floors: dict[str, FloatArray] = field(repr=False)
    day_index: IntArray = field(repr=False)
    daily_pnl: list[dict[str, Any]] = field(default_factory=list)
    consistency: dict[str, float | None] = field(default_factory=dict)


def trading_day_index(ts: IntArray, tz: str, reset_hour: int) -> IntArray:
    """Map timestamps to trading-day ordinals (days start at ``reset_hour`` in ``tz``)."""
    zone = ZoneInfo(tz)
    out = np.empty(len(ts), dtype=np.int64)
    for i, t in enumerate(ts):
        local = datetime.fromtimestamp(int(t) / 1000, tz=UTC).astimezone(zone) - timedelta(hours=reset_hour)
        out[i] = local.date().toordinal()
    return out


def _pass_index(
    params: RuleParams, ts: IntArray, equity: FloatArray, days: IntArray, fill_ts: IntArray | None, size: float
) -> int | None:
    """First observation at or above the target once the minimum number of trading days is reached."""
    if not params.profit_target_pct:
        return None
    target_eq = round(size * (1 + params.profit_target_pct), 2)
    hit = np.flatnonzero(equity >= target_eq)
    if not len(hit):
        return None
    if params.min_trading_days <= 0:
        return int(hit[0])
    if fill_ts is not None and len(fill_ts):
        fts = np.sort(np.asarray(fill_ts))
        fill_days = trading_day_index(fts, params.daily_reset_timezone, params.daily_reset_hour)
        for i in hit:
            if len(set(fill_days[fts <= ts[i]].tolist())) >= params.min_trading_days:
                return int(i)
        return None
    changed = np.r_[0.0, np.diff(equity)] != 0
    for i in hit:
        if len(set(days[: i + 1][changed[: i + 1]].tolist())) >= params.min_trading_days:
            return int(i)
    return None


def evaluate(
    params: RuleParams,
    ts: IntArray,
    equity: FloatArray,
    *,
    fill_ts: IntArray | None = None,
) -> Evaluation:
    """Evaluate rules on equity observations (sorted by time; first value = starting balance)."""
    if len(ts) != len(equity) or len(ts) < 1:
        raise InsufficientData("need at least one equity observation")
    order = np.argsort(ts, kind="stable")
    ts, equity = np.asarray(ts)[order], np.asarray(equity, dtype=np.float64)[order]
    size = params.account_size
    days = trading_day_index(ts, params.daily_reset_timezone, params.daily_reset_hour)

    # --- max drawdown floor
    dd_amount = round(size * params.max_drawdown_pct, 2)  # cents: avoid binary rounding artefacts
    if params.drawdown_type == "static":
        floor = np.full(len(equity), size - dd_amount)
    elif params.drawdown_type == "trailing_intraday":
        floor = np.maximum.accumulate(np.maximum(equity, size)) - dd_amount
    else:  # trailing_eod: high-water mark of end-of-day equity, applied from the next day
        eod_hwm = np.full(len(equity), size)
        hwm = size
        for i in range(len(equity)):
            eod_hwm[i] = hwm
            last_of_day = i == len(equity) - 1 or days[i + 1] != days[i]
            if last_of_day:
                hwm = max(hwm, float(equity[i]))
        floor = eod_hwm - dd_amount
    if params.drawdown_type != "static" and params.trailing_locks_at_start:
        floor = np.minimum(floor, size)

    # --- daily loss floor: start-of-day balance minus the limit
    daily_floor = np.full(len(equity), -np.inf)
    day_start_equity: dict[int, float] = {}
    prev_equity = float(equity[0])
    for i, d in enumerate(days):
        if int(d) not in day_start_equity:
            day_start_equity[int(d)] = prev_equity if i else float(equity[0])
        prev_equity = float(equity[i])
    if params.daily_loss_pct is not None:
        limit = round(size * params.daily_loss_pct, 2)
        daily_floor = np.array([day_start_equity[int(d)] - limit for d in days])

    breaches: list[Breach] = []
    failed_at: int | None = None
    # A rule breach after the evaluation was already passed does not undo the pass.
    pass_idx = _pass_index(params, ts, equity, days, fill_ts, size)
    scan_end = len(equity) if pass_idx is None else pass_idx + 1
    for i in range(scan_end):
        if equity[i] <= floor[i]:
            breaches.append(
                Breach(
                    "max_drawdown",
                    int(ts[i]),
                    float(equity[i]),
                    float(floor[i]),
                    f"equity {equity[i]:,.2f} reached the {params.drawdown_type} drawdown floor {floor[i]:,.2f}",
                )
            )
            failed_at = int(ts[i])
            break
        if equity[i] <= daily_floor[i]:
            breaches.append(
                Breach(
                    "daily_loss",
                    int(ts[i]),
                    float(equity[i]),
                    float(daily_floor[i]),
                    f"equity {equity[i]:,.2f} fell below the daily loss floor {daily_floor[i]:,.2f} "
                    f"(start of day {day_start_equity[int(days[i])]:,.2f})",
                )
            )
            failed_at = int(ts[i])
            break

    if fill_ts is not None and len(fill_ts):
        trading_days = len(
            set(trading_day_index(np.asarray(fill_ts), params.daily_reset_timezone, params.daily_reset_hour).tolist())
        )
    else:
        # without fills: a day counts as traded when equity changed during it
        trading_days = len({int(d) for d, chg in zip(days, np.r_[0.0, np.diff(equity)], strict=True) if chg != 0})

    # daily PnL and consistency
    daily: list[dict[str, Any]] = []
    for d in sorted(day_start_equity):
        idx = np.flatnonzero(days == d)
        end_eq = float(equity[idx[-1]])
        daily.append(
            {
                "day": datetime.fromordinal(d).date().isoformat(),
                "start": day_start_equity[d],
                "end": end_eq,
                "pnl": end_eq - day_start_equity[d],
                "low": float(equity[idx].min()),
            }
        )
    total_profit = float(equity[-1] - size)
    best_day = max((x["pnl"] for x in daily), default=0.0)
    consistency = {
        "best_day_pnl": best_day,
        "total_profit": total_profit,
        "best_day_share": best_day / total_profit if total_profit > 0 else None,
        "limit": params.consistency_max_day_share,
    }

    target_eq = round(size * (1 + params.profit_target_pct), 2) if params.profit_target_pct else None
    passed_at: int | None = None
    if failed_at is None and pass_idx is not None:
        consistent = (
            params.consistency_max_day_share is None
            or consistency["best_day_share"] is None
            or consistency["best_day_share"] <= params.consistency_max_day_share
        )
        if consistent:
            passed_at = int(ts[pass_idx])
    if failed_at is None and params.time_limit_days is not None:
        elapsed_days = (int(ts[-1]) - int(ts[0])) / 86_400_000
        if elapsed_days > params.time_limit_days and passed_at is None:
            breaches.append(
                Breach(
                    "time_limit",
                    int(ts[-1]),
                    elapsed_days,
                    float(params.time_limit_days),
                    f"{elapsed_days:.1f} days elapsed without reaching the target",
                )
            )
            failed_at = int(ts[-1])
    status = "failed" if failed_at is not None else ("passed" if passed_at is not None else "active")

    last = len(equity) - 1
    distance = {
        "to_max_drawdown_floor": float(equity[last] - floor[last]),
        "to_daily_loss_floor": float(equity[last] - daily_floor[last]) if params.daily_loss_pct else None,
        "to_profit_target": float(target_eq - equity[last]) if target_eq is not None else None,
        "max_drawdown_floor": float(floor[last]),
        "daily_loss_floor": float(daily_floor[last]) if params.daily_loss_pct else None,
    }
    progress = None
    if target_eq is not None:
        progress = float((equity[last] - size) / (target_eq - size))
    return Evaluation(
        status=status,
        breaches=breaches,
        passed_at=passed_at,
        target_equity=target_eq,
        progress_to_target=progress,
        trading_days=trading_days,
        distance=distance,
        floors={"max_drawdown": floor, "daily_loss": daily_floor},
        day_index=days,
        daily_pnl=daily,
        consistency=consistency,
    )


def health_score(ev: Evaluation, params: RuleParams, recent_vol_amount: float | None) -> dict[str, Any]:
    """0–100 account health: how many 'typical bad moves' fit inside the tightest limit.

    ``recent_vol_amount`` is a typical adverse move in currency (e.g. the daily equity σ).
    """
    headrooms = [v for k, v in ev.distance.items() if k.startswith("to_") and k != "to_profit_target" and v is not None]
    if ev.status == "failed":
        return {"score": 0.0, "components": {"status": "failed"}, "explanation": "a rule has been breached"}
    tightest = min(headrooms) if headrooms else params.account_size * params.max_drawdown_pct
    budget = params.account_size * params.max_drawdown_pct
    frac = max(0.0, min(1.0, tightest / budget))
    moves = tightest / recent_vol_amount if recent_vol_amount and recent_vol_amount > 0 else None
    moves_score = 1.0 if moves is None else max(0.0, min(1.0, moves / 5.0))
    score = round(100 * (0.6 * frac + 0.4 * moves_score), 1)
    return {
        "score": score,
        "components": {"headroom_fraction": frac, "typical_moves_to_breach": moves},
        "explanation": (
            f"tightest limit has {tightest:,.2f} of headroom ({frac:.0%} of the drawdown budget)"
            + (f", ≈{moves:.1f} typical daily moves" if moves is not None else "")
        ),
    }
