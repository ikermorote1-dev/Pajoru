"""Market DNA service: loads data, runs kernels, wraps outputs in epistemic results."""

from __future__ import annotations

import math
from typing import Any, cast

import numpy as np
from sqlalchemy.orm import Session

from nexus.core.cache import ANALYTICS_CACHE, ResultCache
from nexus.core.epistemics import Result, Status, Uncertainty
from nexus.core.errors import InsufficientData, ValidationFailed
from nexus.core.serialize import jsonable, series_points
from nexus.core.timeutil import HOUR_MS, periods_per_year
from nexus.data.access import Window, load_window
from nexus.data.providers.synthetic import generate_market, ground_truth
from nexus.dna import methods
from nexus.dna.anomalies import return_shocks, score_detections, variance_breaks, volume_spikes
from nexus.dna.correlation import (
    correlation_matrix,
    covariance_to_correlation,
    fisher_ci,
    lead_lag,
    ledoit_wolf,
    log_returns_matrix,
    rolling_correlation,
)
from nexus.dna.fingerprint import FEATURES, find_analogs, fingerprint
from nexus.dna.regimes import fit_gaussian_hmm, regime_segments
from nexus.dna.seasonality import seasonality
from nexus.dna.volatility import estimators, ewma_variance, fit_garch11, rolling_estimators

MAX_HMM_OBS = 6000


def _cached(cache: ResultCache, namespace: str, w: Window, params: dict[str, Any], fn: Any) -> Any:
    key = cache.key(namespace, snapshot=w.snapshot.sha256, resolution=w.resolution, params=params)
    hit = cache.get(key)
    if hit is not None:
        return hit
    value = fn()
    cache.put(key, value)
    return value


def _base_params(w: Window, extra: dict[str, Any]) -> dict[str, Any]:
    return {
        "series_id": w.series.id,
        "series_key": w.series.key,
        "start": int(w.bars.ts[0]),
        "end": int(w.bars.ts[-1]),
        "resolution": w.resolution,
        "bars": len(w.bars),
        **extra,
    }


# --------------------------------------------------------------------------- volatility
def volatility(
    s: Session,
    series_id: int,
    start: int | None,
    end: int | None,
    *,
    window: int = 24 * 30,
    ewma_lambda: float = 0.94,
) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=max(window + 2, 30))
    ppy = periods_per_year(w.resolution)

    def compute() -> dict[str, Any]:
        est = estimators(w.bars)
        rolling = rolling_estimators(w.bars, window)
        r = w.bars.log_returns()
        ew = np.r_[np.nan, ewma_variance(r, ewma_lambda)]
        ann = {k: math.sqrt(v * ppy) if v > 0 else 0.0 for k, v in est.items()}
        n = len(r)
        c2c = ann["close_to_close"]
        # Large-sample standard error of σ̂ for i.i.d. Gaussian returns: σ/√(2n)
        return {
            "annualised": ann,
            "per_bar_variance": est,
            "rolling_annualised": {k: series_points(w.bars.ts, np.sqrt(v * ppy)) for k, v in rolling.items()},
            "ewma_annualised": series_points(w.bars.ts, np.sqrt(ew * ppy)),
            "window_bars": window,
            "ewma_lambda": ewma_lambda,
            "n_returns": n,
            "close_to_close_se": c2c / math.sqrt(2 * n),
        }

    value = _cached(ANALYTICS_CACHE, "dna.vol", w, {"window": window, "lambda": ewma_lambda}, compute)
    c2c = value["annualised"]["close_to_close"]
    return methods.VOLATILITY.result(
        jsonable(value),
        parameters=_base_params(w, {"window": window, "ewma_lambda": ewma_lambda}),
        snapshots=[w.snapshot.sha256],
        uncertainty=Uncertainty(
            kind="se",
            standard_error=value["close_to_close_se"],
            low=c2c - 1.96 * value["close_to_close_se"],
            high=c2c + 1.96 * value["close_to_close_se"],
            level=0.95,
            note="i.i.d. Gaussian approximation for the close-to-close estimate",
        ),
        warnings=w.warnings(),
    )


def garch(s: Session, series_id: int, start: int | None, end: int | None) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=260)
    ppy = periods_per_year(w.resolution)

    def compute() -> dict[str, Any]:
        fit = fit_garch11(w.bars.log_returns())
        cond = np.r_[np.nan, np.sqrt(fit.conditional_var * ppy)]
        return {
            "omega": fit.omega,
            "alpha": fit.alpha,
            "beta": fit.beta,
            "mu": fit.mu,
            "persistence": fit.persistence,
            "half_life_bars": fit.half_life,
            "half_life_hours": None
            if fit.half_life is None
            else fit.half_life * ({"1h": 1, "4h": 4, "1d": 24}.get(w.resolution, 1)),
            "long_run_vol_annualised": None if fit.long_run_var is None else math.sqrt(fit.long_run_var * ppy),
            "loglik": fit.loglik,
            "aic": fit.aic,
            "bic": fit.bic,
            "n": fit.n,
            "converged": fit.converged,
            "optimizer_message": fit.message,
            "standard_errors": fit.standard_errors,
            "ljung_box_squared_std_residuals": fit.ljung_box_sq,
            "conditional_vol_annualised": series_points(w.bars.ts, cond),
        }

    value = _cached(ANALYTICS_CACHE, "dna.garch", w, {}, compute)
    from nexus.control.service import record_model_health

    record_model_health(
        s,
        f"{methods.GARCH.id}:{w.series.key}",
        methods.GARCH.id,
        "ok" if value["converged"] and value["persistence"] < 0.999 else "degraded",
        {
            "persistence": value["persistence"],
            "converged": value["converged"],
            "n": value["n"],
            "snapshot": w.snapshot.sha256,
        },
    )
    warnings = w.warnings()
    if not value["converged"]:
        warnings.append("GARCH optimiser did not converge; treat estimates as unreliable")
    if value["persistence"] > 0.995:
        warnings.append("persistence close to 1 (near-integrated variance); half-life is very uncertain")
    se_alpha = value["standard_errors"].get("alpha")
    return methods.GARCH.result(
        jsonable(value),
        parameters=_base_params(w, {}),
        snapshots=[w.snapshot.sha256],
        uncertainty=None
        if se_alpha is None
        else Uncertainty(
            kind="se", standard_error=se_alpha, note="standard error of α (others in value.standard_errors)"
        ),
        warnings=warnings,
    )


# --------------------------------------------------------------------------- regimes
def regimes(
    s: Session,
    series_id: int,
    start: int | None,
    end: int | None,
    *,
    n_states: int = 2,
    resolution: str | None = None,
    seed: int = 0,
) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, resolution=resolution, min_bars=60 * n_states)
    r = w.bars.log_returns()
    if len(r) > MAX_HMM_OBS:
        raise ValidationFailed(
            f"{len(r)} observations exceed the HMM limit of {MAX_HMM_OBS}; use resolution=4h or 1d",
            details={"max": MAX_HMM_OBS},
        )
    ts = w.bars.ts[1:]

    def compute() -> dict[str, Any]:
        fit = fit_gaussian_hmm(r, n_states, seed=seed)
        ppy = periods_per_year(w.resolution)
        states = [
            {
                "state": k,
                "label": fit.labels[k],
                "mean_return_per_bar": float(fit.means[k]),
                "vol_annualised": float(math.sqrt(fit.variances[k] * ppy)),
                "expected_duration_bars": float(fit.expected_durations[k]),
                "occupancy": float((fit.viterbi == k).mean()),
            }
            for k in range(n_states)
        ]
        out: dict[str, Any] = {
            "states": states,
            "transition_matrix": fit.transmat.tolist(),
            "segments": regime_segments(ts, fit.viterbi, fit.labels),
            "current": {
                "filtered_probabilities": dict(zip(fit.labels, fit.filtered[-1].tolist(), strict=True)),
                "note": "filtered probabilities use data up to the last bar only (given fitted parameters)",
            },
            "filtered_turbulent_probability": series_points(ts, fit.filtered[:, -1]),
            "loglik": fit.loglik,
            "aic": fit.aic,
            "bic": fit.bic,
            "converged": fit.converged,
            "iterations": fit.n_iter,
            "restarts": fit.restarts,
        }
        if w.synthetic and w.series.provider == "synthetic" and w.resolution == "1h":
            m = generate_market(7)
            idx = np.searchsorted(m.ts, ts)
            ok = (idx < len(m.ts)) & (m.ts[np.minimum(idx, len(m.ts) - 1)] == ts)
            if ok.any() and n_states == 2:
                truth = m.regimes[idx[ok]]
                out["ground_truth_check"] = {
                    "accuracy": float((fit.viterbi[ok] == truth).mean()),
                    "note": "agreement of the Viterbi path with the generator's true calm/stressed regimes",
                }
        return out

    value = _cached(ANALYTICS_CACHE, "dna.hmm", w, {"k": n_states, "seed": seed}, compute)
    from nexus.control.service import record_model_health

    record_model_health(
        s,
        f"{methods.REGIMES.id}:{w.series.key}:{n_states}",
        methods.REGIMES.id,
        "ok" if value["converged"] else "degraded",
        {
            "iterations": value["iterations"],
            "bic": value["bic"],
            "converged": value["converged"],
            "snapshot": w.snapshot.sha256,
        },
    )
    warnings = w.warnings()
    if not value["converged"]:
        warnings.append("EM reached the iteration limit before converging")
    return methods.REGIMES.result(
        jsonable(value),
        parameters=_base_params(w, {"n_states": n_states, "seed": seed}),
        snapshots=[w.snapshot.sha256],
        seed=seed,
        warnings=warnings,
    )


# --------------------------------------------------------------------------- anomalies
def anomalies(
    s: Session,
    series_id: int,
    start: int | None,
    end: int | None,
    *,
    shock_threshold: float = 5.0,
    volume_threshold: float = 6.0,
    volume_window: int = 168,
) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=max(volume_window + 10, 80))
    r = w.bars.log_returns()
    ts = w.bars.ts[1:]

    def compute() -> dict[str, Any]:
        shocks, z = return_shocks(ts, r, threshold=shock_threshold)
        spikes, _ = volume_spikes(w.bars.ts, w.bars.volume, window=volume_window, threshold=volume_threshold)
        breaks = variance_breaks(ts, r)
        out: dict[str, Any] = {
            "return_shocks": [a.to_dict() for a in sorted(shocks, key=lambda a: -a.score)],
            "volume_spikes": [a.to_dict() for a in sorted(spikes, key=lambda a: -a.score)],
            "variance_breaks": [a.to_dict() for a in breaks],
            "shock_z": series_points(ts, z),
            "counts": {
                "return_shocks": len(shocks),
                "volume_spikes": len(spikes),
                "variance_breaks": len(breaks),
            },
            "thresholds": {"shock_sigma": shock_threshold, "volume_robust_sigma": volume_threshold},
        }
        if w.series.provider == "synthetic":
            gt_shocks = cast(list[dict[str, Any]], ground_truth(w.series.symbol)["shocks"])
            shocks_gt = np.array(
                [g["ts"] for g in gt_shocks if g["kind"] in ("market_jump", "idio_jump") and ts[0] <= g["ts"] <= ts[-1]]
            )
            spikes_gt = np.array(
                [g["ts"] for g in gt_shocks if g["kind"] == "volume_spike" and ts[0] <= g["ts"] <= ts[-1]]
            )
            tol = 0 if w.resolution == "1h" else int(w.bars.ts[1] - w.bars.ts[0])
            out["ground_truth_check"] = {
                "return_shocks": jsonable(
                    score_detections(np.array([a.ts for a in shocks]), shocks_gt, tolerance_ms=tol)
                ),
                "volume_spikes": jsonable(
                    score_detections(np.array([a.ts for a in spikes]), spikes_gt, tolerance_ms=tol)
                ),
                "note": "detections compared with the generator's injected shocks (known ground truth)",
            }
        return out

    params = {"shock": shock_threshold, "volume": volume_threshold, "vw": volume_window}
    value = _cached(ANALYTICS_CACHE, "dna.anom", w, params, compute)
    return methods.ANOMALIES.result(
        jsonable(value),
        parameters=_base_params(w, params),
        snapshots=[w.snapshot.sha256],
        warnings=w.warnings(),
    )


# --------------------------------------------------------------------------- seasonality & fingerprint
def seasonal_profile(s: Session, series_id: int, start: int | None, end: int | None) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=24 * 14 + 1)
    if int(w.bars.ts[1] - w.bars.ts[0]) > HOUR_MS:
        raise ValidationFailed("seasonality requires hourly (or finer) data")
    r = w.bars.log_returns()
    res = _cached(ANALYTICS_CACHE, "dna.season", w, {}, lambda: seasonality(w.bars.ts[1:], r, w.bars.volume[1:]))
    warnings = w.warnings()
    if res.kruskal_p >= 0.05:
        warnings.append("no statistically significant difference across hours (Kruskal–Wallis p ≥ 0.05)")
    return methods.SEASONALITY.result(
        jsonable(res),
        parameters=_base_params(w, {}),
        snapshots=[w.snapshot.sha256],
        warnings=warnings,
    )


def behaviour_fingerprint(s: Session, series_id: int, start: int | None, end: int | None) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, start, end, min_bars=11)
    f = fingerprint(w.bars, periods_per_year(w.resolution))
    value = {"features": f, "descriptions": dict(FEATURES)}
    return methods.FINGERPRINT.result(
        jsonable(value),
        parameters=_base_params(w, {}),
        snapshots=[w.snapshot.sha256],
        warnings=w.warnings(),
    )


def analogs(
    s: Session,
    series_id: int,
    *,
    window_bars: int,
    k: int = 5,
    horizon_bars: int | None = None,
    step: int | None = None,
    resolution: str | None = None,
) -> Result[dict[str, Any]]:
    w = load_window(s, series_id, resolution=resolution, min_bars=window_bars * 4)
    horizon = horizon_bars or max(1, window_bars // 4)
    stp = step or max(1, window_bars // 10)

    def compute() -> dict[str, Any]:
        q, found, n_cand = find_analogs(
            w.bars,
            window=window_bars,
            step=stp,
            k=k,
            horizon=horizon,
            periods_per_year=periods_per_year(w.resolution),
        )
        outcomes = [a.next_return for a in found if a.next_return is not None]
        return {
            "query": {"start": int(w.bars.ts[-window_bars]), "end": int(w.bars.ts[-1]), "features": q},
            "analogs": [jsonable(a) for a in found],
            "candidates": n_cand,
            "horizon_bars": horizon,
            "subsequent_return_summary": {
                "n": len(outcomes),
                "median": float(np.median(outcomes)) if outcomes else None,
                "min": float(np.min(outcomes)) if outcomes else None,
                "max": float(np.max(outcomes)) if outcomes else None,
            },
        }

    params = {"window": window_bars, "k": k, "horizon": horizon, "step": stp}
    value = _cached(ANALYTICS_CACHE, "dna.analogs", w, params, compute)
    return methods.ANALOGS.result(
        jsonable(value),
        parameters=_base_params(w, params),
        snapshots=[w.snapshot.sha256],
        warnings=[*w.warnings(), f"{len(value['analogs'])} analogs is a very small sample; not a forecast"],
    )


# --------------------------------------------------------------------------- correlation
def _aligned(
    s: Session, series_ids: list[int], start: int | None, end: int | None, resolution: str | None
) -> tuple[list[Window], np.ndarray, dict[str, np.ndarray]]:
    if len(series_ids) < 2:
        raise ValidationFailed("at least two series are required")
    if len(series_ids) > 60:
        raise ValidationFailed("at most 60 series per correlation request")
    windows = [load_window(s, sid, start, end, resolution=resolution, min_bars=10) for sid in series_ids]
    if len({w.synthetic for w in windows}) > 1:
        raise ValidationFailed("cannot mix synthetic and real series in one analysis")
    common: np.ndarray | None = None
    for w in windows:
        common = w.bars.ts if common is None else np.intersect1d(common, w.bars.ts, assume_unique=True)
    assert common is not None
    if len(common) < 30:
        raise InsufficientData("fewer than 30 common timestamps across the series")
    closes = {w.series.symbol + f"#{w.series.id}": w.bars.close[np.searchsorted(w.bars.ts, common)] for w in windows}
    return windows, common, closes


def correlation(
    s: Session,
    series_ids: list[int],
    start: int | None,
    end: int | None,
    *,
    method: str = "pearson",
    resolution: str | None = None,
) -> Result[dict[str, Any]]:
    windows, common, closes = _aligned(s, series_ids, start, end, resolution)
    names, R = log_returns_matrix(closes)
    C = correlation_matrix(R, method)
    n = R.shape[0]
    lo, hi = fisher_ci(C, n)
    lw = ledoit_wolf(R)
    value = {
        "labels": [w.series.symbol for w in windows],
        "series_ids": [w.series.id for w in windows],
        "matrix": C,
        "ci_low": lo,
        "ci_high": hi,
        "n_observations": n,
        "ledoit_wolf": {
            "correlation": covariance_to_correlation(lw.covariance),
            "shrinkage": lw.shrinkage,
            "condition_number_sample": lw.condition_number_sample,
            "condition_number_shrunk": lw.condition_number_shrunk,
        },
        "common_start": int(common[0]),
        "common_end": int(common[-1]),
    }
    warnings = [x for w in windows for x in w.warnings()][:3]
    return methods.CORRELATION.result(
        jsonable(value),
        parameters={
            "series_ids": series_ids,
            "method": method,
            "resolution": resolution,
            "start": int(common[0]),
            "end": int(common[-1]),
            "names": names,
        },
        snapshots=[w.snapshot.sha256 for w in windows],
        uncertainty=Uncertainty(kind="ci", level=0.95, note="Fisher-z intervals per pair in value.ci_low/ci_high"),
        warnings=sorted(set(warnings)),
    )


def lead_lag_scan(
    s: Session,
    a: int,
    b: int,
    start: int | None,
    end: int | None,
    *,
    max_lag: int = 12,
    resolution: str | None = None,
) -> Result[dict[str, Any]]:
    windows, _, closes = _aligned(s, [a, b], start, end, resolution)
    _, R = log_returns_matrix(closes)
    ll = lead_lag(R[:, 0], R[:, 1], max_lag)
    value = jsonable(ll)
    value["interpretation"] = (
        f"{windows[0].series.symbol} leads {windows[1].series.symbol} by {ll.best_lag} bars"
        if ll.best_lag > 0
        else f"{windows[1].series.symbol} leads {windows[0].series.symbol} by {-ll.best_lag} bars"
        if ll.best_lag < 0
        else "strongest correlation is contemporaneous"
    ) + ("" if ll.significant else " (not significant after Bonferroni adjustment)")
    return methods.LEAD_LAG.result(
        value,
        parameters={"a": a, "b": b, "max_lag": max_lag, "resolution": resolution},
        snapshots=[w.snapshot.sha256 for w in windows],
        uncertainty=Uncertainty(
            kind="ci",
            level=0.95,
            low=ll.ci_low,
            high=ll.ci_high,
            note="Bonferroni-adjusted Fisher interval for the best lag",
        ),
        status=Status.ESTIMATED,
    )


def rolling_corr(
    s: Session,
    a: int,
    b: int,
    start: int | None,
    end: int | None,
    *,
    window: int = 24 * 30,
    resolution: str | None = None,
) -> Result[dict[str, Any]]:
    windows, common, closes = _aligned(s, [a, b], start, end, resolution)
    _, R = log_returns_matrix(closes)
    if len(R) <= window:
        raise InsufficientData("window is longer than the common sample")
    rc = rolling_correlation(R[:, 0], R[:, 1], window)
    finite = rc[np.isfinite(rc)]
    value = {
        "points": series_points(common[1:], rc),
        "window": window,
        "min": float(finite.min()),
        "max": float(finite.max()),
        "last": float(finite[-1]),
    }
    return methods.CORRELATION.result(
        value,
        parameters={"a": a, "b": b, "window": window, "resolution": resolution},
        snapshots=[w.snapshot.sha256 for w in windows],
        status=Status.CALCULATED,
    )
