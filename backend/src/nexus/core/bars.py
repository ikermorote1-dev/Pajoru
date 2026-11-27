"""Columnar OHLCV container used by providers, storage and analytics."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from nexus.core.errors import InsufficientData, ValidationFailed
from nexus.core.hashing import snapshot_hash

_MINUTE_MS = 60_000
_AGGREGATION_STEPS_MS = tuple(m * _MINUTE_MS for m in (5, 15, 30, 60, 120, 240, 360, 480, 720, 1440))

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]
BoolArray = npt.NDArray[np.bool_]

PRICE_COLUMNS = ("open", "high", "low", "close")


@dataclass(frozen=True)
class Bars:
    """OHLCV bars sorted by timestamp (UTC epoch ms), one row per bar open time."""

    ts: IntArray
    open: FloatArray
    high: FloatArray
    low: FloatArray
    close: FloatArray
    volume: FloatArray
    quote_volume: FloatArray | None = None
    trades: FloatArray | None = None
    meta: dict[str, object] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        n = len(self.ts)
        for name in ("open", "high", "low", "close", "volume"):
            if len(getattr(self, name)) != n:
                raise ValidationFailed(f"column {name} has length {len(getattr(self, name))}, expected {n}")
        for name in ("quote_volume", "trades"):
            col = getattr(self, name)
            if col is not None and len(col) != n:
                raise ValidationFailed(f"column {name} has wrong length")

    # ------------------------------------------------------------------ construction
    @classmethod
    def empty(cls) -> Bars:
        z = np.zeros(0, dtype=np.float64)
        return cls(np.zeros(0, dtype=np.int64), z, z.copy(), z.copy(), z.copy(), z.copy())

    @classmethod
    def from_rows(cls, rows: list[tuple[int, float, float, float, float, float]]) -> Bars:
        if not rows:
            return cls.empty()
        arr = np.asarray(rows, dtype=np.float64)
        return cls(
            ts=arr[:, 0].astype(np.int64),
            open=arr[:, 1],
            high=arr[:, 2],
            low=arr[:, 3],
            close=arr[:, 4],
            volume=arr[:, 5],
        ).normalised()

    def normalised(self) -> Bars:
        """Sort by timestamp and drop exact duplicate timestamps (last occurrence wins)."""
        if len(self.ts) == 0:
            return self
        order = np.argsort(self.ts, kind="stable")
        ts_sorted = self.ts[order]
        # keep last occurrence of each timestamp
        keep = np.ones(len(ts_sorted), dtype=bool)
        keep[:-1] = ts_sorted[1:] != ts_sorted[:-1]
        idx = order[keep]
        return self.take(idx)

    def take(self, idx: IntArray | BoolArray) -> Bars:
        return Bars(
            ts=self.ts[idx],
            open=self.open[idx],
            high=self.high[idx],
            low=self.low[idx],
            close=self.close[idx],
            volume=self.volume[idx],
            quote_volume=None if self.quote_volume is None else self.quote_volume[idx],
            trades=None if self.trades is None else self.trades[idx],
            meta=dict(self.meta),
        )

    # ------------------------------------------------------------------ access
    def __len__(self) -> int:
        return len(self.ts)

    def slice(self, start_ms: int | None = None, end_ms: int | None = None) -> Bars:
        """Bars with start_ms <= ts <= end_ms (inclusive bounds)."""
        lo = 0 if start_ms is None else int(np.searchsorted(self.ts, start_ms, side="left"))
        hi = len(self.ts) if end_ms is None else int(np.searchsorted(self.ts, end_ms, side="right"))
        return self.take(np.arange(lo, hi))

    def columns(self) -> dict[str, FloatArray]:
        cols: dict[str, FloatArray] = {
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }
        if self.quote_volume is not None:
            cols["quote_volume"] = self.quote_volume
        if self.trades is not None:
            cols["trades"] = self.trades
        return cols

    def snapshot(self, series_key: str) -> str:
        return snapshot_hash(series_key, self.ts, self.columns())

    def log_returns(self) -> FloatArray:
        """Close-to-close log returns; length n-1, aligned to ts[1:]."""
        if len(self) < 2:
            raise InsufficientData("at least two bars are required for returns")
        return np.diff(np.log(self.close))

    def resample(self, step_ms: int) -> Bars:
        """Aggregate to a coarser grid aligned to multiples of step_ms (UTC)."""
        if len(self) == 0:
            return self
        bucket = self.ts - (self.ts % step_ms)
        starts = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
        ends = np.r_[starts[1:], len(self.ts)] - 1
        high = np.maximum.reduceat(self.high, starts)
        low = np.minimum.reduceat(self.low, starts)
        volume = np.add.reduceat(self.volume, starts)
        qv = None if self.quote_volume is None else np.add.reduceat(self.quote_volume, starts)
        tr = None if self.trades is None else np.add.reduceat(self.trades, starts)
        return Bars(
            ts=bucket[starts],
            open=self.open[starts],
            high=high,
            low=low,
            close=self.close[ends],
            volume=volume,
            quote_volume=qv,
            trades=tr,
            meta=dict(self.meta),
        )

    def aggregate_to(self, max_bars: int, native_step_ms: int) -> tuple[Bars, int]:
        """Resample to the finest standard step that yields at most ``max_bars`` bars.

        Unlike point-selection downsampling (e.g. LTTB on closes), aggregation keeps the true range of every
        period: open = first, high = max, low = min, close = last, volume = sum. Buckets are UTC-aligned.
        Returns the aggregated bars and the step used.
        """
        if len(self) <= max_bars:
            return self, native_step_ms
        span = int(self.ts[-1] - self.ts[0]) + native_step_ms
        for step in _AGGREGATION_STEPS_MS:
            if step > native_step_ms and step % native_step_ms == 0 and span / step <= max_bars - 1:
                return self.resample(step), step
        days = max(2, math.ceil(span / (max_bars - 1) / 86_400_000))
        step = days * 86_400_000
        return self.resample(step), step

    def to_records(self) -> list[dict[str, float | int]]:
        out: list[dict[str, float | int]] = []
        for i in range(len(self)):
            rec: dict[str, float | int] = {
                "ts": int(self.ts[i]),
                "open": float(self.open[i]),
                "high": float(self.high[i]),
                "low": float(self.low[i]),
                "close": float(self.close[i]),
                "volume": float(self.volume[i]),
            }
            out.append(rec)
        return out


def align_closes(series: dict[str, Bars]) -> tuple[IntArray, dict[str, FloatArray]]:
    """Inner-join several series on timestamp and return aligned close prices."""
    if not series:
        raise ValidationFailed("no series to align")
    common: IntArray | None = None
    for bars in series.values():
        common = bars.ts if common is None else np.intersect1d(common, bars.ts, assume_unique=True)
    assert common is not None
    aligned: dict[str, FloatArray] = {}
    for key, bars in series.items():
        idx = np.searchsorted(bars.ts, common)
        aligned[key] = bars.close[idx]
    return common, aligned
