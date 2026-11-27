"""Declarative research notebooks (ADR-009).

A notebook is an ordered list of cells. Analysis cells call **whitelisted** analyses with
parameters; there is no server-side code execution. A notebook is itself a reproducible
run kind: its manifest records every input snapshot, so it can be published and verified.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus.core.errors import NexusError, ValidationFailed
from nexus.core.runs import register_kind
from nexus.core.timeutil import to_ms


def _range(args: dict[str, Any]) -> tuple[int | None, int | None]:
    return (to_ms(args["start"]) if args.get("start") else None, to_ms(args["end"]) if args.get("end") else None)


def _dna(fn_name: str) -> Callable[[Session, dict[str, Any]], Any]:
    def call(s: Session, a: dict[str, Any]) -> Any:
        from nexus.dna import service

        fn = getattr(service, fn_name)
        extra = {k: v for k, v in a.items() if k not in ("series_id", "start", "end")}
        return fn(s, int(a["series_id"]), *_range(a), **extra)

    return call


def _correlation(s: Session, a: dict[str, Any]) -> Any:
    from nexus.dna import service

    return service.correlation(
        s,
        [int(x) for x in a["series_ids"]],
        *_range(a),
        method=a.get("method", "pearson"),
        resolution=a.get("resolution"),
    )


def _tail(s: Session, a: dict[str, Any]) -> Any:
    from nexus.risk import service

    return service.series_tail_risk(s, int(a["series_id"]), *_range(a), level=float(a.get("level", 0.99)))


def _event_study(s: Session, a: dict[str, Any]) -> Any:
    from nexus.events import service

    return service.study(
        s,
        [int(x) for x in a["series_ids"]],
        event_ids=a.get("event_ids"),
        category=a.get("category"),
        placebo_draws=int(a.get("placebo_draws", 100)),
    )


def _experiment(s: Session, a: dict[str, Any]) -> Any:
    from nexus.quant.experiments import run_experiment

    result, _ = run_experiment(s, a)
    return {"status": "estimated", "value": result}


ANALYSES: dict[str, Callable[[Session, dict[str, Any]], Any]] = {
    "dna.volatility": _dna("volatility"),
    "dna.garch": _dna("garch"),
    "dna.regimes": _dna("regimes"),
    "dna.anomalies": _dna("anomalies"),
    "dna.seasonality": _dna("seasonal_profile"),
    "dna.fingerprint": _dna("behaviour_fingerprint"),
    "dna.correlation": _correlation,
    "risk.tail": _tail,
    "events.study": _event_study,
    "quant.experiment": _experiment,
}


class Cell(BaseModel):
    type: str = Field(pattern="^(markdown|analysis)$")
    text: str | None = Field(default=None, max_length=20_000)
    analysis: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class NotebookSpec(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    cells: list[Cell] = Field(min_length=1, max_length=50)


@register_kind("quant.notebook")
def run_notebook(s: Session, raw: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    spec = NotebookSpec(**raw)
    outputs: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    for i, cell in enumerate(spec.cells):
        if cell.type == "markdown":
            outputs.append({"cell": i, "type": "markdown", "text": cell.text or ""})
            continue
        if cell.analysis not in ANALYSES:
            raise ValidationFailed(
                f"cell {i}: analysis {cell.analysis!r} is not allowed", details={"allowed": sorted(ANALYSES)}
            )
        try:
            res = ANALYSES[cell.analysis](s, cell.args)
            payload = res if isinstance(res, dict) else res.model_dump(mode="json")
            for h in (payload.get("provenance") or {}).get("data_snapshots", []):
                snapshots.append({"cell": i, "sha256": h})
            outputs.append({"cell": i, "type": "analysis", "analysis": cell.analysis, "ok": True, "output": payload})
        except NexusError as exc:
            outputs.append(
                {
                    "cell": i,
                    "type": "analysis",
                    "analysis": cell.analysis,
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                }
            )
    return {"name": spec.name, "cells": outputs}, snapshots
