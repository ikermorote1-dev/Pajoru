"""Vectorised backtester with explicit execution and cost model (System 08).

Timing convention (no look-ahead):
* the signal at bar t uses information up to the close of bar t;
* the position is filled at the next bar's open — in continuous 24/7 markets the next open
  equals the previous close, so the filled position earns the close-to-close return of bar t+1;
* each change of position pays commission + slippage on the traded notional;
* perpetual-futures funding: a long position pays ``rate × position`` at each funding time
  (a short receives it), using the rate published for that settlement.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import stats

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import InsufficientData
from nexus.quant.stats import psr_of, sharpe


@dataclass(frozen=True)
class CostModel:
    commission_rate_per_fill: float = 0.00005  # 0.005 % (MyFundedPerps published rate)
    slippage_bps: float = 1.0
    include_funding: bool = True

    @property
    def rate_per_unit_turnover(self) -> float:
        return self.commission_rate_per_fill + self.slippage_bps / 1e4


@dataclass
class BacktestResult:
    ts: IntArray
    positions: FloatArray  # position held during each bar (aligned with ts)
    gross: FloatArray  # per-bar gross log-return contribution
    costs: FloatArray
    funding: FloatArray
    net: FloatArray
    metrics: dict[str, float] = field(default_factory=dict)


def align_funding(bars: Bars, funding_ts: IntArray, funding_rate: FloatArray) -> FloatArray:
    """Funding rate settled at each bar's open time (0 when no settlement in that bar)."""
    out = np.zeros(len(bars))
    if len(funding_ts) == 0:
        return out
    step = int(np.median(np.diff(bars.ts))) if len(bars) > 1 else 0
    idx = np.searchsorted(bars.ts, funding_ts, side="right") - 1
    ok = (idx >= 0) & (funding_ts < bars.ts[-1] + step)  # settlements after the last bar are ignored
    np.add.at(out, idx[ok], funding_rate[ok])
    return out


def run_backtest(
    bars: Bars, signal: FloatArray, costs: CostModel, periods_per_year: float, funding_per_bar: FloatArray | None = None
) -> BacktestResult:
    n = len(bars)
    if n < 3 or len(signal) != n:
        raise InsufficientData("backtest needs at least 3 bars and one signal value per bar")
    r = np.r_[0.0, np.diff(np.log(bars.close))]  # return of bar t (close t-1 → close t)
    held = np.r_[0.0, signal[:-1]]  # position held during bar t was decided at the close of t-1
    turnover = np.abs(np.diff(np.r_[0.0, held]))
    gross = held * r
    cost = turnover * costs.rate_per_unit_turnover
    fund = np.zeros(n)
    if costs.include_funding and funding_per_bar is not None:
        fund = -held * funding_per_bar
    net = gross - cost + fund
    res = BacktestResult(ts=bars.ts, positions=held, gross=gross, costs=cost, funding=fund, net=net)
    res.metrics = performance(net, held, turnover, periods_per_year, gross=gross, costs=cost, funding=fund)
    return res


def performance(
    net: FloatArray,
    held: FloatArray,
    turnover: FloatArray,
    ppy: float,
    *,
    gross: FloatArray | None = None,
    costs: FloatArray | None = None,
    funding: FloatArray | None = None,
) -> dict[str, float]:
    n = len(net)
    equity = np.exp(np.cumsum(net))
    peak = np.maximum.accumulate(np.r_[1.0, equity])[1:]
    dd = 1 - equity / peak
    years = n / ppy
    total = float(equity[-1] - 1)
    ann_ret = float(math.exp(float(net.sum()) / years) - 1) if years > 0 else float("nan")
    sd = float(net.std(ddof=1)) if n > 1 else 0.0
    downside = net[net < 0]
    dsd = float(np.sqrt(np.mean(downside**2))) if len(downside) else 0.0
    active = held != 0
    sr = sharpe(net)
    out = {
        "bars": float(n),
        "years": years,
        "total_return": total,
        "annual_return": ann_ret,
        "annual_vol": sd * math.sqrt(ppy),
        "sharpe": sr * math.sqrt(ppy),
        "sortino": float(net.mean() / dsd * math.sqrt(ppy)) if dsd > 0 else 0.0,
        "max_drawdown": float(dd.max()) if n else 0.0,
        "calmar": ann_ret / float(dd.max()) if n and dd.max() > 0 else 0.0,
        "hit_rate": float((net[active] > 0).mean()) if active.any() else 0.0,
        "exposure": float(np.abs(held).mean()),
        "turnover_per_year": float(turnover.sum() / years) if years > 0 else 0.0,
        "trades": float(np.count_nonzero(turnover)),
        "psr": psr_of(net),
        "skew": float(stats.skew(net)) if n > 2 else 0.0,
        "kurtosis": float(stats.kurtosis(net, fisher=False)) if n > 3 else 3.0,
    }
    if gross is not None and costs is not None:
        out["gross_total_log_return"] = float(gross.sum())
        out["cost_total_log_return"] = float(costs.sum())
        out["funding_total_log_return"] = float(funding.sum()) if funding is not None else 0.0
    return out
