"""Registry of reproducible run kinds.

Every research artefact that can be published and verified (Quant Lab experiments,
notebooks, Butterfly simulations, event studies…) registers a deterministic runner:
``runner(session, spec) -> (result, data_snapshots)``. The Research Network (System 12)
re-executes runners from stored manifests to verify reproducibility.
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from typing import Any

import numpy as np
import scipy
from sqlalchemy.orm import Session

from nexus import __version__
from nexus.core.errors import ValidationFailed
from nexus.core.hashing import hash_object, result_hash
from nexus.core.timeutil import now_ms

Runner = Callable[[Session, dict[str, Any]], tuple[dict[str, Any], list[dict[str, Any]]]]
_KINDS: dict[str, Runner] = {}


def register_kind(kind: str) -> Callable[[Runner], Runner]:
    def decorator(fn: Runner) -> Runner:
        _KINDS[kind] = fn
        return fn

    return decorator


def runner_for(kind: str) -> Runner:
    _load()
    if kind not in _KINDS:
        raise ValidationFailed(f"unknown run kind {kind!r}", details={"kinds": sorted(_KINDS)})
    return _KINDS[kind]


def kinds() -> list[str]:
    _load()
    return sorted(_KINDS)


def _load() -> None:
    import importlib

    for module in ("nexus.quant.experiments", "nexus.quant.notebook", "nexus.butterfly.service"):
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as exc:
            if exc.name != module:
                raise


def engine_info() -> dict[str, str]:
    return {
        "nexus": __version__,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
    }


def execute(kind: str, s: Session, spec: dict[str, Any]) -> dict[str, Any]:
    """Run and wrap with a reproducibility manifest."""
    result, snapshots = runner_for(kind)(s, spec)
    manifest = {"kind": kind, "spec": spec, "data": snapshots, "engine": engine_info(), "executed_at": now_ms()}
    return {
        "result": result,
        "manifest": manifest,
        "manifest_hash": hash_object({k: v for k, v in manifest.items() if k not in ("executed_at", "engine")}),
        "result_hash": result_hash(result),
    }
