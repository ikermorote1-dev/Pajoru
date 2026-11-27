"""Causal signal library (System 08).

A signal maps information available at the close of bar t to a target position for bar
t+1, in [−max_leverage, max_leverage]. Every signal is registered with a parameter space
and is subject to the truncation-invariance (leakage) audit: computing it on data up to
t must give the same value at t as computing it on the full series.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from nexus.core.bars import Bars, FloatArray
from nexus.core.errors import ValidationFailed
from nexus.core.numerics import rolling_mean, rolling_var


@dataclass(frozen=True)
class Param:
    name: str
    kind: str  # int | float
    default: float
    low: float
    high: float
    description: str


@dataclass(frozen=True)
class SignalSpec:
    name: str
    family: str
    description: str
    params: tuple[Param, ...]
    fn: Callable[..., FloatArray] = field(repr=False)
    needs_funding: bool = False

    def defaults(self) -> dict[str, float]:
        return {p.name: p.default for p in self.params}

    def validate(self, params: dict[str, Any]) -> dict[str, float]:
        out = self.defaults()
        for k, v in params.items():
            spec = next((p for p in self.params if p.name == k), None)
            if spec is None:
                raise ValidationFailed(f"unknown parameter {k!r} for signal {self.name}")
            value = float(v)
            if not spec.low <= value <= spec.high:
                raise ValidationFailed(f"{k} must be in [{spec.low}, {spec.high}]")
            out[k] = int(value) if spec.kind == "int" else value
        return out

    def compute(self, bars: Bars, params: dict[str, Any], funding: FloatArray | None = None) -> FloatArray:
        p = self.validate(params)
        if self.needs_funding:
            if funding is None:
                raise ValidationFailed(f"signal {self.name} needs a funding-rate series")
            pos = self.fn(bars, funding, **p)
        else:
            pos = self.fn(bars, **p)
        out: FloatArray = np.nan_to_num(np.asarray(pos, dtype=np.float64), nan=0.0)
        return out


REGISTRY: dict[str, SignalSpec] = {}


def register(spec: SignalSpec) -> SignalSpec:
    REGISTRY[spec.name] = spec
    return spec


def get_signal(name: str) -> SignalSpec:
    if name not in REGISTRY:
        raise ValidationFailed(f"unknown signal {name!r}", details={"signals": sorted(REGISTRY)})
    return REGISTRY[name]


# --------------------------------------------------------------------------- implementations
def _ma_crossover(b: Bars, fast: int, slow: int) -> FloatArray:
    if fast >= slow:
        raise ValidationFailed("fast window must be shorter than slow window")
    f, s = rolling_mean(b.close, fast), rolling_mean(b.close, slow)
    out: FloatArray = np.where(np.isnan(s), 0.0, np.sign(f - s))
    return out


def _tsmom(b: Bars, lookback: int) -> FloatArray:
    lc = np.log(b.close)
    out = np.zeros(len(b))
    out[lookback:] = np.sign(lc[lookback:] - lc[:-lookback])
    return out


def _donchian(b: Bars, lookback: int) -> FloatArray:
    n = len(b)
    pos = np.zeros(n)
    state = 0.0
    hi = b.high
    lo = b.low
    for t in range(n):
        if t >= lookback:
            prior_hi = hi[t - lookback : t].max()
            prior_lo = lo[t - lookback : t].min()
            if b.close[t] > prior_hi:
                state = 1.0
            elif b.close[t] < prior_lo:
                state = -1.0
        pos[t] = state
    return pos


def _zscore_reversion(b: Bars, lookback: int, entry_z: float, exit_z: float) -> FloatArray:
    m = rolling_mean(b.close, lookback)
    sd = np.sqrt(rolling_var(b.close, lookback))
    with np.errstate(invalid="ignore", divide="ignore"):
        z = (b.close - m) / sd
    pos = np.zeros(len(b))
    state = 0.0
    for t in range(len(b)):
        zt = z[t]
        if np.isfinite(zt):
            if state == 0.0 and abs(zt) >= entry_z:
                state = -np.sign(zt)
            elif state != 0.0 and abs(zt) <= exit_z:
                state = 0.0
        pos[t] = state
    return pos


def _vol_target_trend(
    b: Bars, lookback: int, vol_window: int, target_vol: float, max_leverage: float, periods_per_year: float = 8760.0
) -> FloatArray:
    base = _tsmom(b, lookback)
    r = np.r_[0.0, np.diff(np.log(b.close))]
    vol = np.sqrt(rolling_var(r, vol_window) * periods_per_year)
    with np.errstate(invalid="ignore", divide="ignore"):
        scale = np.where(vol > 0, target_vol / vol, 0.0)
    out: FloatArray = np.clip(np.nan_to_num(base * scale), -max_leverage, max_leverage)
    return out


def _funding_carry(b: Bars, funding: FloatArray, threshold: float, smoothing: int) -> FloatArray:
    """Fade crowded positioning: short when trailing funding is high, long when it is very negative."""
    f = rolling_mean(np.nan_to_num(funding), smoothing)
    out: FloatArray = np.where(f > threshold, -1.0, np.where(f < -threshold, 1.0, 0.0))
    return np.where(np.isnan(f), 0.0, out)


register(
    SignalSpec(
        "ma_crossover",
        "trend",
        "Long when the fast simple moving average is above the slow one, short otherwise.",
        (
            Param("fast", "int", 24, 2, 500, "fast SMA window (bars)"),
            Param("slow", "int", 168, 5, 2000, "slow SMA window (bars)"),
        ),
        _ma_crossover,
    )
)
register(
    SignalSpec(
        "tsmom",
        "trend",
        "Time-series momentum: sign of the trailing log return.",
        (Param("lookback", "int", 168, 2, 5000, "lookback (bars)"),),
        _tsmom,
    )
)
register(
    SignalSpec(
        "donchian",
        "breakout",
        "Enter long above the prior N-bar high, short below the prior N-bar low; hold otherwise.",
        (Param("lookback", "int", 72, 5, 2000, "channel length (bars)"),),
        _donchian,
    )
)
register(
    SignalSpec(
        "zscore_reversion",
        "mean_reversion",
        "Fade deviations of price from its rolling mean beyond entry_z standard deviations; exit inside exit_z.",
        (
            Param("lookback", "int", 72, 5, 2000, "rolling window (bars)"),
            Param("entry_z", "float", 2.0, 0.5, 5.0, "entry threshold (σ)"),
            Param("exit_z", "float", 0.5, 0.0, 3.0, "exit threshold (σ)"),
        ),
        _zscore_reversion,
    )
)
register(
    SignalSpec(
        "vol_target_trend",
        "trend",
        "Time-series momentum scaled to a target annualised volatility.",
        (
            Param("lookback", "int", 168, 2, 5000, "momentum lookback (bars)"),
            Param("vol_window", "int", 168, 10, 5000, "volatility window (bars)"),
            Param("target_vol", "float", 0.4, 0.05, 2.0, "target annualised volatility"),
            Param("max_leverage", "float", 2.0, 0.1, 5.0, "position cap"),
        ),
        _vol_target_trend,
    )
)
register(
    SignalSpec(
        "funding_carry",
        "carry",
        "Perpetual-futures funding fade: short when trailing funding exceeds a threshold.",
        (
            Param("threshold", "float", 0.0002, 0.0, 0.01, "funding-rate threshold per interval"),
            Param("smoothing", "int", 3, 1, 200, "number of funding observations averaged"),
        ),
        _funding_carry,
        needs_funding=True,
    )
)


def leakage_audit(
    spec: SignalSpec,
    bars: Bars,
    params: dict[str, Any],
    *,
    funding: FloatArray | None = None,
    cuts: int = 12,
    seed: int = 0,
) -> dict[str, Any]:
    """Truncation-invariance check at random cut points (R01)."""
    full = spec.compute(bars, params, funding)
    rng = np.random.Generator(np.random.PCG64(seed))
    n = len(bars)
    points = sorted(set(rng.integers(max(10, n // 10), n - 1, cuts).tolist()))
    max_dev = 0.0
    failures: list[int] = []
    for t in points:
        part = spec.compute(bars.take(np.arange(t + 1)), params, None if funding is None else funding[: t + 1])
        dev = float(np.max(np.abs(part - full[: t + 1])))
        max_dev = max(max_dev, dev)
        if dev > 1e-12:
            failures.append(int(bars.ts[t]))
    return {
        "signal": spec.name,
        "params": spec.validate(params),
        "cut_points": len(points),
        "max_deviation": max_dev,
        "passed": not failures,
        "failing_cuts": failures[:10],
    }
