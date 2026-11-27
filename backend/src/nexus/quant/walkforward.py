"""Walk-forward optimisation and robustness analysis (System 08).

Parameter selection in each fold sees **only** the training slice of strategy returns
(asserted by recording the last timestamp used for selection). Signals are computed on
the full series once, which is safe because every registered signal passes the
truncation-invariance audit.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import InsufficientData, ValidationFailed
from nexus.quant.backtest import CostModel, performance, run_backtest
from nexus.quant.signals import SignalSpec
from nexus.quant.stats import deflated_sharpe, pbo_cscv, psr_of, sharpe

OBJECTIVES = ("psr", "sharpe", "sortino", "calmar")


def expand_grid(grid: dict[str, list[float]], spec: SignalSpec) -> list[dict[str, float]]:
    if not grid:
        return [spec.defaults()]
    keys = sorted(grid)
    combos = []
    for values in itertools.product(*(grid[k] for k in keys)):
        params = dict(zip(keys, values, strict=True))
        try:
            combos.append(spec.validate(params))
        except ValidationFailed:
            continue
    if spec.name == "ma_crossover":
        combos = [c for c in combos if c["fast"] < c["slow"]]
    if not combos:
        raise ValidationFailed("parameter grid has no valid combination")
    return combos


def _score(net: FloatArray, objective: str, ppy: float) -> float:
    if len(net) < 10 or np.std(net) == 0:
        return -np.inf
    if objective == "psr":
        v = psr_of(net)
        return v if np.isfinite(v) else -np.inf
    m = performance(net, np.ones(len(net)), np.zeros(len(net)), ppy)
    return float(m[objective]) if objective in m else float(sharpe(net))


@dataclass
class Fold:
    train_start: int
    train_end: int
    test_start: int
    test_end: int
    chosen: dict[str, float]
    train_score: float
    train_sharpe: float
    test_sharpe: float
    selection_data_end: int  # last timestamp seen by parameter selection (must be < test_start)


@dataclass
class WalkForwardResult:
    folds: list[Fold]
    oos_ts: IntArray
    oos_net: FloatArray
    oos_metrics: dict[str, float]
    is_sharpe_mean: float
    oos_sharpe_mean: float
    trials: int
    dsr: dict[str, float]
    parameter_frequency: dict[str, int]
    pbo: dict[str, Any] | None = None
    grid_results: list[dict[str, Any]] = field(default_factory=list)


def walk_forward(
    bars: Bars,
    spec: SignalSpec,
    grid: list[dict[str, float]],
    costs: CostModel,
    ppy: float,
    *,
    train_bars: int,
    test_bars: int,
    objective: str = "psr",
    funding_per_bar: FloatArray | None = None,
    funding_raw: FloatArray | None = None,
    compute_pbo: bool = True,
) -> WalkForwardResult:
    if objective not in OBJECTIVES:
        raise ValidationFailed(f"objective must be one of {OBJECTIVES}")
    n = len(bars)
    if n < train_bars + test_bars:
        raise InsufficientData("series shorter than one train + test window")
    # strategy returns for every configuration on the full series (signals are causal)
    nets = []
    for params in grid:
        sig = spec.compute(bars, params, funding_raw)
        nets.append(run_backtest(bars, sig, costs, ppy, funding_per_bar).net)
    M = np.column_stack(nets)  # (T, N)
    folds: list[Fold] = []
    oos_parts: list[FloatArray] = []
    oos_ts_parts: list[IntArray] = []
    freq: dict[str, int] = {}
    start = 0
    while start + train_bars + test_bars <= n:
        tr = slice(start, start + train_bars)
        te = slice(start + train_bars, start + train_bars + test_bars)
        train_view = M[tr]  # selection sees only this slice
        scores = [_score(train_view[:, j], objective, ppy) for j in range(M.shape[1])]
        j = int(np.argmax(scores))
        key = ",".join(f"{k}={v:g}" for k, v in sorted(grid[j].items()))
        freq[key] = freq.get(key, 0) + 1
        folds.append(
            Fold(
                train_start=int(bars.ts[tr.start]),
                train_end=int(bars.ts[tr.stop - 1]),
                test_start=int(bars.ts[te.start]),
                test_end=int(bars.ts[te.stop - 1]),
                chosen=grid[j],
                train_score=float(scores[j]),
                train_sharpe=float(sharpe(train_view[:, j]) * np.sqrt(ppy)),
                test_sharpe=float(sharpe(M[te, j]) * np.sqrt(ppy)),
                selection_data_end=int(bars.ts[tr.stop - 1]),
            )
        )
        oos_parts.append(M[te, j])
        oos_ts_parts.append(bars.ts[te])
        start += test_bars
    if not folds:
        raise InsufficientData("no complete walk-forward fold")
    oos = np.concatenate(oos_parts)
    oos_ts = np.concatenate(oos_ts_parts)
    held_proxy = np.ones(len(oos))
    trials = len(grid) * len(folds)
    sr_var = float(np.var([sharpe(M[:, k]) for k in range(M.shape[1])], ddof=1)) if M.shape[1] > 1 else None
    result = WalkForwardResult(
        folds=folds,
        oos_ts=oos_ts,
        oos_net=oos,
        oos_metrics=performance(oos, held_proxy, np.zeros(len(oos)), ppy),
        is_sharpe_mean=float(np.mean([f.train_sharpe for f in folds])),
        oos_sharpe_mean=float(np.mean([f.test_sharpe for f in folds])),
        trials=trials,
        dsr=deflated_sharpe(oos, n_trials=max(len(grid), 1), sr_variance=sr_var),
        parameter_frequency=freq,
    )
    if compute_pbo and M.shape[1] >= 2 and len(M) >= 16 * 10:
        p = pbo_cscv(M, 16 if len(M) >= 160 else 8)
        result.pbo = {
            "pbo": p.pbo,
            "n_combinations": p.n_combinations,
            "performance_degradation_slope": p.performance_degradation_slope,
            "prob_oos_loss": p.prob_oos_loss,
        }
    result.grid_results = [
        {"params": grid[k], "full_sample_sharpe": float(sharpe(M[:, k]) * np.sqrt(ppy))} for k in range(M.shape[1])
    ]
    return result


def cost_sensitivity(
    bars: Bars,
    signal: FloatArray,
    costs: CostModel,
    ppy: float,
    multipliers: list[float],
    funding_per_bar: FloatArray | None = None,
) -> list[dict[str, float]]:
    out = []
    for m in multipliers:
        c = CostModel(costs.commission_rate_per_fill * m, costs.slippage_bps * m, costs.include_funding)
        met = run_backtest(bars, signal, c, ppy, funding_per_bar).metrics
        out.append(
            {
                "multiplier": m,
                "sharpe": met["sharpe"],
                "annual_return": met["annual_return"],
                "max_drawdown": met["max_drawdown"],
            }
        )
    return out


def parameter_surface(
    bars: Bars,
    spec: SignalSpec,
    grid: list[dict[str, float]],
    costs: CostModel,
    ppy: float,
    funding_per_bar: FloatArray | None = None,
    funding_raw: FloatArray | None = None,
) -> list[dict[str, Any]]:
    """Full-sample Sharpe across the grid (in-sample; used to judge stability, not to select)."""
    out = []
    for params in grid:
        sig = spec.compute(bars, params, funding_raw)
        met = run_backtest(bars, sig, costs, ppy, funding_per_bar).metrics
        out.append(
            {"params": params, "sharpe": met["sharpe"], "max_drawdown": met["max_drawdown"], "trades": met["trades"]}
        )
    return out
