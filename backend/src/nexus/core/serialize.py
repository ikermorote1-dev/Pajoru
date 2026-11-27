"""Conversion of analytical outputs to strict JSON (NaN/Inf → null, numpy → Python)."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from typing import Any

import numpy as np


def jsonable(obj: Any) -> Any:
    if obj is None or isinstance(obj, str | bool):
        return obj
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, int | np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, np.ndarray):
        if obj.dtype.kind in "iub":
            return obj.tolist()
        return [jsonable(v) for v in obj.tolist()]
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj) if f.repr}
    if isinstance(obj, Mapping):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple | set | frozenset):
        return [jsonable(v) for v in obj]
    if hasattr(obj, "model_dump"):
        return jsonable(obj.model_dump(mode="python"))
    return str(obj)


def series_points(ts: np.ndarray, values: np.ndarray, *, max_points: int = 2000) -> list[list[Any]]:
    """[[ts, value], ...] downsampled with LTTB for charting (finite values only)."""
    from nexus.core.numerics import lttb

    mask = np.isfinite(values)
    t, v = ts[mask], values[mask]
    if len(t) > max_points:
        idx = lttb(t.astype(np.float64), v, max_points)
        t, v = t[idx], v[idx]
    return [[int(a), float(b)] for a, b in zip(t, v, strict=True)]
