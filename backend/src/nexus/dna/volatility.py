"""Volatility estimators, EWMA and GARCH(1,1) (System 01).

All estimators return **per-bar variance**; annualise with ``periods_per_year``.
References
----------
* Parkinson (1980) *The Extreme Value Method for Estimating the Variance of the Rate of Return*.
* Garman & Klass (1980) *On the Estimation of Security Price Volatilities from Historical Data*.
* Rogers & Satchell (1991) *Estimating Variance from High, Low and Closing Prices*.
* Yang & Zhang (2000) *Drift-Independent Volatility Estimation Based on High, Low, Open, and Close Prices*.
* J.P. Morgan/Reuters (1996) *RiskMetrics — Technical Document* (EWMA, λ = 0.94).
* Bollerslev (1986) *Generalized Autoregressive Conditional Heteroskedasticity*.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.signal import lfilter

from nexus.core.bars import Bars, FloatArray
from nexus.core.errors import InsufficientData
from nexus.core.numerics import ewma, rolling_mean, rolling_var

LN2 = math.log(2.0)


def _logs(b: Bars) -> tuple[FloatArray, FloatArray, FloatArray]:
    hl = np.log(b.high / b.low)
    co = np.log(b.close / b.open)
    return hl, co, np.log(b.close)


def close_to_close_var(b: Bars) -> float:
    r = b.log_returns()
    if len(r) < 2:
        raise InsufficientData("close-to-close variance needs at least 3 bars")
    return float(np.var(r, ddof=1))


def parkinson_terms(b: Bars) -> FloatArray:
    hl = np.log(b.high / b.low)
    out: FloatArray = hl * hl / (4.0 * LN2)
    return out


def garman_klass_terms(b: Bars) -> FloatArray:
    hl, co, _ = _logs(b)
    out: FloatArray = 0.5 * hl * hl - (2.0 * LN2 - 1.0) * co * co
    return out


def rogers_satchell_terms(b: Bars) -> FloatArray:
    out: FloatArray = np.log(b.high / b.close) * np.log(b.high / b.open) + np.log(b.low / b.close) * np.log(
        b.low / b.open
    )
    return out


def yang_zhang_var(b: Bars) -> float:
    n = len(b) - 1
    if n < 3:
        raise InsufficientData("Yang–Zhang needs at least 4 bars")
    overnight = np.log(b.open[1:] / b.close[:-1])
    open_close = np.log(b.close[1:] / b.open[1:])
    rs = rogers_satchell_terms(b.take(np.arange(1, len(b))))
    k = 0.34 / (1.34 + (n + 1) / (n - 1))
    return float(np.var(overnight, ddof=1) + k * np.var(open_close, ddof=1) + (1 - k) * rs.mean())


def estimators(b: Bars) -> dict[str, float]:
    """All range and close-based per-bar variance estimates for a window."""
    if len(b) < 4:
        raise InsufficientData("volatility estimators need at least 4 bars")
    return {
        "close_to_close": close_to_close_var(b),
        "parkinson": float(parkinson_terms(b).mean()),
        "garman_klass": float(garman_klass_terms(b).mean()),
        "rogers_satchell": float(rogers_satchell_terms(b).mean()),
        "yang_zhang": yang_zhang_var(b),
    }


def rolling_estimators(b: Bars, window: int) -> dict[str, FloatArray]:
    """Causal rolling per-bar variance; value at index t uses bars t-window+1..t.

    Close-to-close is aligned to bars (index 0 is NaN because it has no return).
    """
    r = np.r_[np.nan, np.diff(np.log(b.close))]
    c2c = np.full(len(b), np.nan)
    if len(b) > window:
        c2c[1:] = rolling_var(r[1:], window)
    return {
        "close_to_close": c2c,
        "parkinson": rolling_mean(parkinson_terms(b), window),
        "garman_klass": rolling_mean(garman_klass_terms(b), window),
        "rogers_satchell": rolling_mean(rogers_satchell_terms(b), window),
    }


def ewma_variance(r: FloatArray, lam: float = 0.94) -> FloatArray:
    """RiskMetrics EWMA variance; value at t includes r[t] (nowcast). Causal."""
    return ewma(r * r, lam)


# --------------------------------------------------------------------------- GARCH(1,1)
@dataclass
class GarchFit:
    omega: float
    alpha: float
    beta: float
    mu: float
    persistence: float
    half_life: float | None
    long_run_var: float | None
    loglik: float
    aic: float
    bic: float
    n: int
    converged: bool
    message: str
    standard_errors: dict[str, float | None] = field(default_factory=dict)
    conditional_var: FloatArray = field(default_factory=lambda: np.zeros(0), repr=False)
    ljung_box_sq: dict[str, float] = field(default_factory=dict)


SCALE = 100.0  # optimise on percentage returns for numerical conditioning


def _garch_var(x2: FloatArray, omega: float, alpha: float, beta: float, var0: float) -> FloatArray:
    """σ²_t = ω + α x²_{t-1} + β σ²_{t-1}, σ²_0 = var0 (backcast). Linear filter → C speed."""
    sig2 = np.empty(len(x2))
    sig2[0] = var0
    if len(x2) > 1:
        u = omega + alpha * x2[:-1]
        y, _ = lfilter([1.0], [1.0, -beta], u, zi=[beta * var0])
        sig2[1:] = y
    return sig2


def _nll(params: FloatArray, x2: FloatArray, var0: float) -> float:
    omega, alpha, beta = (float(p) for p in params)
    if omega <= 0 or alpha < 0 or beta < 0 or alpha + beta >= 0.9999:
        return 1e12
    sig2 = _garch_var(x2, omega, alpha, beta, var0)
    if np.any(sig2 <= 0) or not np.all(np.isfinite(sig2)):
        return 1e12
    return float(0.5 * np.sum(np.log(2 * np.pi) + np.log(sig2) + x2 / sig2))


def _numerical_hessian(f: object, x: FloatArray, args: tuple[object, ...]) -> FloatArray:
    fn = f  # callable(params, *args) -> float
    k = len(x)
    h = np.maximum(np.abs(x) * 1e-4, 1e-6)
    H = np.zeros((k, k))
    for i in range(k):
        for j in range(i, k):
            ei = np.zeros(k)
            ej = np.zeros(k)
            ei[i] = h[i]
            ej[j] = h[j]
            fpp = fn(x + ei + ej, *args)  # type: ignore[operator]
            fpm = fn(x + ei - ej, *args)  # type: ignore[operator]
            fmp = fn(x - ei + ej, *args)  # type: ignore[operator]
            fmm = fn(x - ei - ej, *args)  # type: ignore[operator]
            H[i, j] = H[j, i] = (fpp - fpm - fmp + fmm) / (4 * h[i] * h[j])
    return H


def ljung_box(x: FloatArray, lags: int = 10) -> dict[str, float]:
    """Ljung–Box Q statistic and p-value for autocorrelation up to ``lags``."""
    from scipy.stats import chi2

    n = len(x)
    x = x - x.mean()
    denom = float(np.dot(x, x))
    if n <= lags + 1 or denom == 0:
        return {"q": float("nan"), "p_value": float("nan"), "lags": float(lags)}
    acf = np.array([np.dot(x[:-k], x[k:]) / denom for k in range(1, lags + 1)])
    q = n * (n + 2) * np.sum(acf**2 / (n - np.arange(1, lags + 1)))
    return {"q": float(q), "p_value": float(chi2.sf(q, lags)), "lags": float(lags)}


def fit_garch11(r: FloatArray) -> GarchFit:
    """Gaussian quasi-maximum-likelihood GARCH(1,1) with constant mean.

    Parameters are reported in the units of ``r`` (ω in squared return units).
    """
    r = np.asarray(r, dtype=np.float64)
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 250:
        raise InsufficientData("GARCH(1,1) needs at least 250 returns", details={"n": n})
    mu = float(r.mean())
    x = (r - mu) * SCALE
    x2 = x * x
    var0 = float(x2.mean())
    if var0 == 0:
        raise InsufficientData("returns have zero variance")
    best = None
    for a0, b0 in ((0.05, 0.90), (0.10, 0.80), (0.20, 0.70), (0.03, 0.95)):
        start = np.array([var0 * (1 - a0 - b0), a0, b0])
        res = minimize(
            _nll,
            start,
            args=(x2, var0),
            method="L-BFGS-B",
            bounds=[(1e-8 * var0, 10 * var0), (0.0, 0.999), (0.0, 0.999)],
        )
        if best is None or res.fun < best.fun:
            best = res
    assert best is not None
    omega_s, alpha, beta = (float(v) for v in best.x)
    persistence = alpha + beta
    converged = bool(best.success) and persistence < 0.9999
    se: dict[str, float | None] = {"omega": None, "alpha": None, "beta": None}
    try:
        H = _numerical_hessian(_nll, best.x, (x2, var0))
        cov = np.linalg.inv(H)
        diag = np.diag(cov)
        if np.all(diag > 0):
            se = {
                "omega": float(np.sqrt(diag[0])) / SCALE**2,
                "alpha": float(np.sqrt(diag[1])),
                "beta": float(np.sqrt(diag[2])),
            }
    except np.linalg.LinAlgError:
        pass
    sig2 = _garch_var(x2, omega_s, alpha, beta, var0) / SCALE**2
    loglik = -float(best.fun) + n * math.log(SCALE)  # change of variables x = SCALE·r
    k = 4  # mu, omega, alpha, beta
    std_resid = (r - mu) / np.sqrt(sig2)
    return GarchFit(
        omega=omega_s / SCALE**2,
        alpha=alpha,
        beta=beta,
        mu=mu,
        persistence=persistence,
        half_life=(math.log(0.5) / math.log(persistence)) if 0 < persistence < 1 else None,
        long_run_var=(omega_s / (1 - persistence) / SCALE**2) if persistence < 1 else None,
        loglik=loglik,
        aic=2 * k - 2 * loglik,
        bic=k * math.log(n) - 2 * loglik,
        n=n,
        converged=converged,
        message=str(best.message),
        standard_errors=se,
        conditional_var=sig2,
        ljung_box_sq=ljung_box(std_resid**2, 10),
    )


def simulate_garch11(
    n: int, omega: float, alpha: float, beta: float, rng: np.random.Generator, *, mu: float = 0.0
) -> FloatArray:
    """Simulate a Gaussian GARCH(1,1) path (used in tests and the Butterfly engine)."""
    z = rng.standard_normal(n)
    out = np.empty(n)
    var = omega / (1 - alpha - beta)
    prev = 0.0
    for t in range(n):
        if t:
            var = omega + alpha * prev * prev + beta * var
        prev = math.sqrt(var) * z[t]
        out[t] = mu + prev
    return out
