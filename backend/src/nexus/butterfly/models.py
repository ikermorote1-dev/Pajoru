"""Stochastic return models for the Butterfly Engine (System 04).

All simulators return log-return paths of shape (n_paths, horizon) and take an explicit
``numpy.random.Generator``; with the same seed the output is bit-identical.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from nexus.core.bars import FloatArray
from nexus.core.errors import InsufficientData, ValidationFailed
from nexus.dna.volatility import fit_garch11

MODELS = ("gbm", "bootstrap", "garch_fhs", "jump_diffusion")


@dataclass(frozen=True)
class Calibration:
    model: str
    mu: float  # per-bar drift of log returns
    sigma: float  # per-bar volatility
    params: dict[str, float]
    residuals: FloatArray | None = field(default=None, repr=False, compare=False)


def stationary_bootstrap_matrix(
    n: int, n_paths: int, horizon: int, mean_block: float, rng: np.random.Generator
) -> np.ndarray:
    """Vectorised Politis–Romano indices of shape (n_paths, horizon) into a history of length n."""
    p = 1.0 / max(mean_block, 1.0)
    restart = rng.random((n_paths, horizon)) < p
    restart[:, 0] = True
    starts = rng.integers(0, n, (n_paths, horizon))
    pos = np.arange(horizon)
    last = np.maximum.accumulate(np.where(restart, pos[None, :], 0), axis=1)
    rows = np.arange(n_paths)[:, None]
    out: np.ndarray = (starts[rows, last] + (pos[None, :] - last)) % n
    return out


def calibrate(model: str, r: FloatArray) -> Calibration:
    r = r[np.isfinite(r)]
    if len(r) < 100:
        raise InsufficientData("models need at least 100 historical returns to calibrate")
    mu, sd = float(r.mean()), float(r.std(ddof=1))
    if model == "gbm":
        return Calibration("gbm", mu, sd, {})
    if model == "bootstrap":
        return Calibration("bootstrap", mu, sd, {"mean_block": 24.0})
    if model == "garch_fhs":
        fit = fit_garch11(r)
        resid = (r - fit.mu) / np.sqrt(fit.conditional_var)
        return Calibration(
            "garch_fhs",
            mu,
            sd,
            {
                "omega": fit.omega,
                "alpha": fit.alpha,
                "beta": fit.beta,
                "last_var": float(fit.conditional_var[-1]),
                "persistence": fit.persistence,
            },
            residuals=resid[np.isfinite(resid)],
        )
    if model == "jump_diffusion":
        med = float(np.median(r))
        mad = float(np.median(np.abs(r - med)) * 1.4826)
        jumps = np.abs(r - med) > 4 * mad
        body = r[~jumps]
        lam = float(jumps.mean())
        return Calibration(
            "jump_diffusion",
            float(body.mean()),
            float(body.std(ddof=1)),
            {
                "lambda": lam,
                "jump_mu": float(r[jumps].mean()) if jumps.any() else 0.0,
                "jump_sigma": float(r[jumps].std(ddof=1)) if jumps.sum() > 1 else 0.0,
            },
        )
    raise ValidationFailed(f"unknown model {model!r}", details={"models": list(MODELS)})


def simulate(
    cal: Calibration,
    r_hist: FloatArray,
    n_paths: int,
    horizon: int,
    rng: np.random.Generator,
    *,
    vol_multiplier: float = 1.0,
    drift_override: float | None = None,
) -> FloatArray:
    mu = cal.mu if drift_override is None else drift_override
    if cal.model == "gbm":
        z = rng.standard_normal((n_paths, horizon))
        out: FloatArray = mu + cal.sigma * vol_multiplier * z
        return out
    if cal.model == "bootstrap":
        hist = r_hist[np.isfinite(r_hist)]
        centred = hist - hist.mean()
        idx = stationary_bootstrap_matrix(len(centred), n_paths, horizon, cal.params["mean_block"], rng)
        out = mu + centred[idx] * vol_multiplier
        return out
    if cal.model == "garch_fhs":
        resid = cal.residuals
        if resid is None or len(resid) < 50:
            raise ValidationFailed("GARCH-FHS calibration has no standardised residuals")
        z = resid[rng.integers(0, len(resid), (n_paths, horizon))]
        var = np.full(n_paths, cal.params["last_var"])
        eps_prev = np.zeros(n_paths)
        out = np.empty((n_paths, horizon))
        om, a, b = cal.params["omega"], cal.params["alpha"], cal.params["beta"]
        for t in range(horizon):
            var = om + a * eps_prev**2 + b * var if t else var
            eps = np.sqrt(var) * z[:, t] * vol_multiplier
            out[:, t] = mu + eps
            eps_prev = eps / vol_multiplier
        return out
    if cal.model == "jump_diffusion":
        lam = cal.params["lambda"]
        n_jumps = rng.poisson(lam, (n_paths, horizon))
        jump = n_jumps * cal.params["jump_mu"] + np.sqrt(n_jumps) * cal.params["jump_sigma"] * rng.standard_normal(
            (n_paths, horizon)
        )
        out = mu + cal.sigma * vol_multiplier * rng.standard_normal((n_paths, horizon)) + jump * vol_multiplier
        return out
    raise ValidationFailed(f"unknown model {cal.model!r}")


def path_statistics(log_paths: FloatArray) -> dict[str, FloatArray]:
    cum = np.cumsum(log_paths, axis=1)
    price = np.exp(cum)
    peak = np.maximum.accumulate(np.concatenate([np.ones((len(price), 1)), price], axis=1), axis=1)[:, 1:]
    max_dd = np.max(1 - price / peak, axis=1)
    return {"terminal_return": price[:, -1] - 1, "max_drawdown": max_dd, "price": price}


def binomial_se(p: float, n: int) -> float:
    return math.sqrt(max(p * (1 - p), 0.0) / n) if n else float("nan")
