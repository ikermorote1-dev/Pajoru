"""Canonical hashing for snapshots, manifests and results.

Hashes must be stable across processes, platforms and dict orderings, because
they are the basis of reproducibility verification (System 12).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import numpy.typing as npt


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalise(obj: Any, float_digits: int | None) -> Any:
    if isinstance(obj, Mapping):
        return {str(k): _normalise(v, float_digits) for k, v in obj.items()}
    if isinstance(obj, np.ndarray):
        return [_normalise(v, float_digits) for v in obj.tolist()]
    if isinstance(obj, str | bytes):
        return obj if isinstance(obj, str) else obj.hex()
    if isinstance(obj, Sequence):
        return [_normalise(v, float_digits) for v in obj]
    if isinstance(obj, bool | np.bool_):
        return bool(obj)
    if isinstance(obj, int | np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        value = float(obj)
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        if float_digits is not None:
            # Round to significant digits so that harmless last-bit differences
            # between BLAS builds do not change result hashes.
            return float(f"{value:.{float_digits}g}")
        return value
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return _normalise(obj.model_dump(mode="json"), float_digits)
    raise TypeError(f"cannot canonicalise object of type {type(obj).__name__}")


def canonical_json(obj: Any, *, float_digits: int | None = None) -> bytes:
    """Deterministic JSON bytes: sorted keys, no whitespace, normalised numbers."""
    return json.dumps(_normalise(obj, float_digits), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def hash_object(obj: Any, *, float_digits: int | None = None) -> str:
    return sha256_hex(canonical_json(obj, float_digits=float_digits))


def result_hash(obj: Any) -> str:
    """Hash used to compare research outputs: 10 significant digits."""
    return hash_object(obj, float_digits=10)


def snapshot_hash(
    series_key: str,
    ts: npt.NDArray[np.int64],
    columns: Mapping[str, npt.NDArray[np.float64]],
) -> str:
    """SHA-256 over the exact bytes of a series slice.

    Invariant to the order in which rows were supplied (rows are sorted by
    timestamp first) and to the order of the columns mapping. Any change of
    any value, including the last bit of a float, changes the hash.
    """
    order = np.argsort(ts, kind="stable")
    h = hashlib.sha256()
    h.update(series_key.encode("utf-8"))
    h.update(b"\x00ts\x00")
    h.update(np.ascontiguousarray(ts[order], dtype="<i8").tobytes())
    for name in sorted(columns):
        values = np.ascontiguousarray(columns[name][order], dtype="<f8")
        # Normalise NaN payloads and signed zeros so that semantically equal data hashes equally.
        values = np.where(np.isnan(values), np.float64("nan"), values) + 0.0
        h.update(b"\x00" + name.encode("utf-8") + b"\x00")
        h.update(values.tobytes())
    return h.hexdigest()
