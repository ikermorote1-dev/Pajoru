"""Correlation analytics (System 01) and shared helpers for the Market Twin (System 02).

References
----------
* Fisher (1921) z-transformation for correlation confidence intervals.
* Ledoit & Wolf (2004) *A well-conditioned estimator for large-dimensional covariance matrices*.
* Mantegna (1999) *Hierarchical structure in financial markets* (distance √(2(1−ρ))).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import norm, rankdata

from nexus.core.bars import FloatArray
from nexus.core.errors import InsufficientData, ValidationFailed
from nexus.core.numerics import ewma, rolling_sum


def log_returns_matrix(closes: dict[str, FloatArray]) -> tuple[list[str], FloatArray]:
    names = list(closes)
    if not names:
        raise ValidationFailed("no series")
    prices = np.column_stack([closes[k] for k in names])
    if np.any(prices <= 0):
        raise ValidationFailed("prices must be positive")
    out: FloatArray = np.diff(np.log(prices), axis=0)
    return names, out


def correlation_matrix(R: FloatArray, method: str = "pearson") -> FloatArray:
    if R.shape[0] < 3:
        raise InsufficientData("correlation needs at least 3 observations")
    X = R
    if method == "spearman":
        X = np.apply_along_axis(rankdata, 0, R)
    elif method != "pearson":
        raise ValidationFailed("method must be 'pearson' or 'spearman'")
    C = np.corrcoef(X, rowvar=False)
    C = np.atleast_2d(C)
    np.fill_diagonal(C, 1.0)
    out: FloatArray = np.clip(np.nan_to_num(C), -1.0, 1.0)
    return out


def fisher_ci(rho: FloatArray | float, n: int, level: float = 0.95) -> tuple[FloatArray, FloatArray]:
    """Confidence interval for Pearson correlation via the Fisher z-transform."""
    if n <= 3:
        raise InsufficientData("Fisher interval needs n > 3")
    r = np.clip(np.asarray(rho, dtype=np.float64), -0.999999, 0.999999)
    z = np.arctanh(r)
    half = norm.ppf(0.5 + level / 2) / math.sqrt(n - 3)
    return np.tanh(z - half), np.tanh(z + half)


def rolling_correlation(x: FloatArray, y: FloatArray, window: int) -> FloatArray:
    """Causal trailing-window Pearson correlation."""
    n = len(x)
    if n != len(y):
        raise ValidationFailed("series must have equal length")
    sx, sy = rolling_sum(x, window), rolling_sum(y, window)
    sxx, syy, sxy = rolling_sum(x * x, window), rolling_sum(y * y, window), rolling_sum(x * y, window)
    cov = sxy - sx * sy / window
    vx = sxx - sx * sx / window
    vy = syy - sy * sy / window
    with np.errstate(invalid="ignore", divide="ignore"):
        out: FloatArray = cov / np.sqrt(vx * vy)
    return np.clip(out, -1.0, 1.0)


def ewma_correlation(x: FloatArray, y: FloatArray, lam: float = 0.97) -> FloatArray:
    """Causal EWMA correlation (zero-mean returns assumption, RiskMetrics style)."""
    cxy, cxx, cyy = ewma(x * y, lam), ewma(x * x, lam), ewma(y * y, lam)
    with np.errstate(invalid="ignore", divide="ignore"):
        out: FloatArray = cxy / np.sqrt(cxx * cyy)
    return np.clip(out, -1.0, 1.0)


@dataclass(frozen=True)
class ShrunkCovariance:
    covariance: FloatArray
    shrinkage: float
    target_scale: float
    condition_number_sample: float
    condition_number_shrunk: float


def ledoit_wolf(R: FloatArray) -> ShrunkCovariance:
    """Ledoit–Wolf shrinkage towards a scaled identity (same estimator as scikit-learn)."""
    n, p = R.shape
    if n < 2:
        raise InsufficientData("Ledoit–Wolf needs at least 2 observations")
    X = R - R.mean(axis=0)
    S = X.T @ X / n
    mu = float(np.trace(S)) / p
    X2 = X * X
    beta_raw = float(np.sum(X2.T @ X2)) / n
    delta_raw = float(np.sum((X.T @ X) ** 2)) / n**2
    beta = (beta_raw - delta_raw) / (p * n)
    delta = (delta_raw - 2.0 * mu * float(np.trace(S)) + p * mu * mu) / p
    beta = min(beta, delta)
    shrinkage = 0.0 if delta == 0 else beta / delta
    shrunk = (1.0 - shrinkage) * S + shrinkage * mu * np.eye(p)
    return ShrunkCovariance(
        covariance=shrunk,
        shrinkage=float(shrinkage),
        target_scale=mu,
        condition_number_sample=float(np.linalg.cond(S)),
        condition_number_shrunk=float(np.linalg.cond(shrunk)),
    )


def covariance_to_correlation(cov: FloatArray) -> FloatArray:
    d = np.sqrt(np.diag(cov))
    out: FloatArray = cov / np.outer(d, d)
    np.fill_diagonal(out, 1.0)
    return out


def mantegna_distance(C: FloatArray) -> FloatArray:
    out: FloatArray = np.sqrt(np.clip(2.0 * (1.0 - C), 0.0, 4.0))
    return out


@dataclass(frozen=True)
class LeadLag:
    lags: list[int]
    correlations: list[float]
    best_lag: int
    best_correlation: float
    ci_low: float
    ci_high: float
    n: int
    significant: bool


def lead_lag(x: FloatArray, y: FloatArray, max_lag: int = 12, level: float = 0.95) -> LeadLag:
    """corr(x_t, y_{t+k}) for k in [-max_lag, max_lag]. Positive best lag ⇒ x leads y.

    Significance uses a Bonferroni-adjusted Fisher interval over the 2·max_lag+1 lags tested.
    """
    if len(x) != len(y):
        raise ValidationFailed("series must have equal length")
    n = len(x)
    if n < 4 * max_lag + 10:
        raise InsufficientData("not enough observations for the requested lag range")
    lags = list(range(-max_lag, max_lag + 1))
    cors: list[float] = []
    for k in lags:
        if k >= 0:
            a, b = x[: n - k], y[k:]
        else:
            a, b = x[-k:], y[: n + k]
        cors.append(float(np.corrcoef(a, b)[0, 1]))
    j = int(np.argmax(np.abs(cors)))
    n_eff = n - abs(lags[j])
    adj_level = 1 - (1 - level) / len(lags)
    lo, hi = fisher_ci(cors[j], n_eff, adj_level)
    significant = bool(lo > 0 or hi < 0)
    return LeadLag(lags, cors, lags[j], cors[j], float(lo), float(hi), n_eff, significant)
