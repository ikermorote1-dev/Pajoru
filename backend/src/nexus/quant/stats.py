"""Statistics for honest strategy evaluation (System 08).

References
----------
* Bailey & López de Prado (2012) *The Sharpe Ratio Efficient Frontier* — Probabilistic Sharpe Ratio.
* Bailey & López de Prado (2014) *The Deflated Sharpe Ratio* — selection-bias correction.
* Bailey, Borwein, López de Prado & Zhu (2014) *The Probability of Backtest Overfitting* — CSCV.
* Politis & Romano (1994) *The Stationary Bootstrap*.
* Benjamini & Hochberg (1995) false discovery rate.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from scipy import stats

from nexus.core.bars import FloatArray
from nexus.core.errors import InsufficientData, ValidationFailed

EULER_GAMMA = 0.5772156649015329


def sharpe(r: FloatArray) -> float:
    """Per-period Sharpe ratio (not annualised)."""
    sd = float(np.std(r, ddof=1))
    return float(np.mean(r)) / sd if sd > 0 else 0.0


def psr(sr: float, n: int, skew: float, kurt: float, sr_benchmark: float = 0.0) -> float:
    """Probabilistic Sharpe Ratio. ``sr`` per period; ``kurt`` is the (non-excess) kurtosis."""
    if n < 2:
        return float("nan")
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom <= 0:
        return float("nan")
    return float(stats.norm.cdf((sr - sr_benchmark) * math.sqrt(n - 1) / math.sqrt(denom)))


def psr_of(r: FloatArray, sr_benchmark: float = 0.0) -> float:
    r = r[np.isfinite(r)]
    if len(r) < 10 or np.std(r) == 0:
        return float("nan")
    return psr(sharpe(r), len(r), float(stats.skew(r)), float(stats.kurtosis(r, fisher=False)), sr_benchmark)


def expected_max_sharpe(sr_variance: float, n_trials: int) -> float:
    """Expected maximum of ``n_trials`` independent Sharpe estimates under the null (per period)."""
    if n_trials <= 1:
        return 0.0
    a = (1 - EULER_GAMMA) * stats.norm.ppf(1 - 1.0 / n_trials)
    b = EULER_GAMMA * stats.norm.ppf(1 - 1.0 / (n_trials * math.e))
    return float(math.sqrt(max(sr_variance, 0.0)) * (a + b))


def deflated_sharpe(r: FloatArray, *, n_trials: int, sr_variance: float | None = None) -> dict[str, float]:
    """DSR: PSR against the Sharpe ratio expected from the best of ``n_trials`` null strategies.

    If ``sr_variance`` (variance of Sharpe estimates across trials) is unknown, the
    asymptotic variance of a single Sharpe estimate under the null, 1/(n−1), is used.
    """
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 10:
        raise InsufficientData("DSR needs at least 10 returns")
    var = sr_variance if sr_variance is not None else 1.0 / (n - 1)
    sr0 = expected_max_sharpe(var, n_trials)
    sr_hat = sharpe(r)
    return {
        "sharpe": sr_hat,
        "expected_max_sharpe_null": sr0,
        "n_trials": float(n_trials),
        "dsr": psr(sr_hat, n, float(stats.skew(r)), float(stats.kurtosis(r, fisher=False)), sr0),
        "psr_vs_zero": psr(sr_hat, n, float(stats.skew(r)), float(stats.kurtosis(r, fisher=False)), 0.0),
    }


@dataclass(frozen=True)
class PBOResult:
    pbo: float
    n_combinations: int
    logits: list[float]
    performance_degradation_slope: float
    prob_oos_loss: float


def pbo_cscv(M: FloatArray, n_splits: int = 16, max_combinations: int = 5000, seed: int = 0) -> PBOResult:
    """Probability of Backtest Overfitting via Combinatorially Symmetric Cross-Validation.

    ``M`` is a T×N matrix of per-period returns of N strategy configurations.
    """
    T, N = M.shape
    if N < 2:
        raise ValidationFailed("PBO needs at least two strategy configurations")
    if n_splits % 2 or n_splits < 4:
        raise ValidationFailed("n_splits must be an even number ≥ 4")
    if n_splits * 5 > T:
        raise InsufficientData("not enough observations for the requested number of splits")
    size = T // n_splits
    blocks = M[: size * n_splits].reshape(n_splits, size, N)
    s1 = blocks.sum(axis=1)  # (S, N)
    s2 = (blocks**2).sum(axis=1)
    combos = list(itertools.combinations(range(n_splits), n_splits // 2))
    if len(combos) > max_combinations:
        rng = np.random.Generator(np.random.PCG64(seed))
        combos = [combos[i] for i in rng.choice(len(combos), max_combinations, replace=False)]
    logits: list[float] = []
    is_best: list[float] = []
    oos_best: list[float] = []
    all_idx = set(range(n_splits))
    for c in combos:
        ins = list(c)
        oos = sorted(all_idx - set(c))
        n_obs = size * len(ins)

        def sr(idx: list[int], n_obs: int = n_obs) -> FloatArray:
            a = s1[idx].sum(axis=0)
            b = s2[idx].sum(axis=0)
            mean = a / n_obs
            var = np.maximum(b / n_obs - mean**2, 1e-30)
            out: FloatArray = mean / np.sqrt(var)
            return out

        sr_in, sr_out = sr(ins), sr(oos)
        best = int(np.argmax(sr_in))
        rank = float(stats.rankdata(sr_out)[best]) / (N + 1)  # relative OOS rank in (0, 1)
        logits.append(math.log(rank / (1 - rank)))
        is_best.append(float(sr_in[best]))
        oos_best.append(float(sr_out[best]))
    lg = np.array(logits)
    slope = float(np.polyfit(is_best, oos_best, 1)[0]) if len(set(is_best)) > 1 else float("nan")
    return PBOResult(
        pbo=float((lg <= 0).mean()),
        n_combinations=len(combos),
        logits=lg.tolist(),
        performance_degradation_slope=slope,
        prob_oos_loss=float((np.array(oos_best) < 0).mean()),
    )


def stationary_bootstrap_indices(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """Politis–Romano stationary bootstrap: geometric block lengths with mean ``mean_block``."""
    p = 1.0 / max(mean_block, 1.0)
    idx = np.empty(n, dtype=np.int64)
    idx[0] = rng.integers(n)
    restart = rng.random(n) < p
    starts = rng.integers(0, n, n)
    for t in range(1, n):
        idx[t] = starts[t] if restart[t] else (idx[t - 1] + 1) % n
    return idx


def bootstrap_sharpe_ci(
    r: FloatArray, *, n_boot: int = 500, mean_block: float = 24.0, level: float = 0.95, seed: int = 0
) -> tuple[float, float]:
    r = r[np.isfinite(r)]
    if len(r) < 30:
        raise InsufficientData("bootstrap needs at least 30 returns")
    rng = np.random.Generator(np.random.PCG64(seed))
    vals = np.empty(n_boot)
    for i in range(n_boot):
        vals[i] = sharpe(r[stationary_bootstrap_indices(len(r), mean_block, rng)])
    a = (1 - level) / 2
    return float(np.quantile(vals, a)), float(np.quantile(vals, 1 - a))


def benjamini_hochberg(pvalues: list[float], q: float = 0.05) -> list[bool]:
    p = np.asarray(pvalues, dtype=np.float64)
    m = len(p)
    if m == 0:
        return []
    order = np.argsort(p)
    thresh = q * (np.arange(1, m + 1) / m)
    passed = p[order] <= thresh
    k = int(np.max(np.flatnonzero(passed))) + 1 if passed.any() else 0
    out = np.zeros(m, dtype=bool)
    out[order[:k]] = True
    return out.tolist()
