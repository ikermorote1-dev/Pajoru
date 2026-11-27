"""Market Twin service (System 02)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.serialize import jsonable
from nexus.core.timeutil import periods_per_year, resolution_ms
from nexus.dna.correlation import log_returns_matrix
from nexus.dna.service import _aligned
from nexus.twin.network import mean_displacement, snapshot, timeline

TWIN = register(
    MethodCard(
        id="twin.network",
        name="Correlation network (Market Twin)",
        system="market_twin",
        status=Status.ESTIMATED,
        summary="Correlation of log returns → Mantegna distance → minimum spanning tree, average-linkage clusters, "
        "3-D layout by classical MDS refined with SMACOF stress majorisation (Procrustes-aligned between frames), "
        "and absorption ratio.",
        assumptions=("Correlation is a meaningful similarity for the chosen window and resolution.",),
        limitations=(
            "Network topology changes with the window length; compare several windows.",
            "The 3-D layout compresses the distance matrix into three dimensions; distances are approximate "
            "(see the stress value). The MST and clusters are computed on exact distances.",
            "Edges are statistical co-movement, not causal links.",
        ),
        references=(
            "Mantegna (1999)",
            "Kritzman, Li, Page & Rigobon (2011)",
            "Gower (1975) Procrustes",
            "de Leeuw (1977) SMACOF; Borg & Groenen (2005) Modern Multidimensional Scaling",
        ),
    )
)


def network(
    s: Session,
    series_ids: list[int],
    start: int | None,
    end: int | None,
    *,
    resolution: str | None,
    method: str = "pearson",
    threshold: float = 0.5,
    window: int | None = None,
    step: int | None = None,
) -> Any:
    windows, common, closes = _aligned(s, series_ids, start, end, resolution)
    labels = [w.series.symbol for w in windows]
    _, R = log_returns_matrix(closes)
    res = windows[0].resolution
    ppy = periods_per_year(res)
    ts = common[1:]
    snap = snapshot(labels, R, int(ts[0]), int(ts[-1]), ppy=ppy, method=method)
    value: dict[str, Any] = {
        "labels": labels,
        "series_ids": [w.series.id for w in windows],
        "resolution": res,
        "current": snap.to_json(threshold),
        "threshold": threshold,
    }
    if window:
        stp = step or max(1, window // 4)
        frames = timeline(labels, ts, R, window=window, step=stp, ppy=ppy, method=method)
        value["timeline"] = [f.to_json(threshold) for f in frames]
        value["timeline_meta"] = {
            "window": window,
            "step": stp,
            "frames": len(frames),
            "bar_ms": resolution_ms(res),
            "mean_node_displacement": mean_displacement(frames),
        }
    warnings = sorted({x for w in windows for x in w.warnings()})
    return TWIN.result(
        jsonable(value),
        parameters={
            "series_ids": series_ids,
            "method": method,
            "threshold": threshold,
            "window": window,
            "step": step,
            "resolution": res,
        },
        snapshots=[w.snapshot.sha256 for w in windows],
        warnings=warnings,
    )
