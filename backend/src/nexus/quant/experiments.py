"""Quant Lab experiments: specification, deterministic runner, versioning, notebooks (System 08)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.errors import NotFound, PermissionDenied, ValidationFailed
from nexus.core.runs import execute, register_kind
from nexus.core.serialize import jsonable, series_points
from nexus.core.timeutil import now_ms, periods_per_year, to_ms
from nexus.data.access import load_window
from nexus.data.registry import get_series, load_funding
from nexus.db.models import Experiment
from nexus.quant.backtest import CostModel, align_funding, run_backtest
from nexus.quant.signals import REGISTRY, get_signal, leakage_audit
from nexus.quant.stats import bootstrap_sharpe_ci, deflated_sharpe
from nexus.quant.walkforward import cost_sensitivity, expand_grid, parameter_surface, walk_forward

EXPERIMENT = register(
    MethodCard(
        id="quant.experiment",
        name="Quant Lab experiment",
        system="quant_laboratory",
        status=Status.ESTIMATED,
        summary="Causal signal → next-bar execution backtest with commission, slippage and funding; validation by "
        "single run, hold-out or walk-forward; Probabilistic and Deflated Sharpe Ratios; PBO by CSCV; "
        "stationary-bootstrap Sharpe intervals; cost sensitivity; leakage audit.",
        assumptions=(
            "Fills at the next bar's open (= previous close in 24/7 markets) plus fixed slippage.",
            "No market impact beyond the slippage parameter; unlimited liquidity at that cost.",
        ),
        limitations=(
            "A backtest is a hypothesis test on one historical path, not evidence of future returns.",
            "Deflated Sharpe counts the trials recorded in this experiment lineage; untracked trials "
            "elsewhere are not counted.",
            "Parameter surfaces are in-sample and are shown for stability only.",
        ),
        references=("Bailey & López de Prado (2014)", "Bailey et al. (2014) PBO", "Politis & Romano (1994)"),
    )
)


class CostSpec(BaseModel):
    commission_rate_per_fill: float = Field(default=0.00005, ge=0, lt=0.01)
    slippage_bps: float = Field(default=1.0, ge=0, le=500)
    include_funding: bool = True


class ValidationSpec(BaseModel):
    method: str = Field(default="walk_forward", pattern="^(single|holdout|walk_forward)$")
    train_bars: int = Field(default=24 * 120, ge=50, le=200_000)
    test_bars: int = Field(default=24 * 30, ge=20, le=200_000)
    holdout_fraction: float = Field(default=0.3, gt=0.05, lt=0.9)
    objective: str = Field(default="psr", pattern="^(psr|sharpe|sortino|calmar)$")


class ExperimentSpec(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    hypothesis: str | None = Field(default=None, max_length=2000)
    series_id: int
    start: str | None = None
    end: str | None = None
    resolution: str | None = Field(default=None, pattern="^(1h|4h|1d)$")
    signal: str
    params: dict[str, float] = Field(default_factory=dict)
    grid: dict[str, list[float]] = Field(default_factory=dict)
    funding_series_id: int | None = None
    costs: CostSpec = Field(default_factory=CostSpec)
    validation: ValidationSpec = Field(default_factory=ValidationSpec)
    cost_multipliers: list[float] = Field(default_factory=lambda: [0.0, 1.0, 2.0, 4.0], max_length=10)
    bootstrap: int = Field(default=300, ge=0, le=5000)
    seed: int = Field(default=0, ge=0)
    lineage_trials: int = Field(default=1, ge=1, description="number of versions in this lineage (set by the server)")


def _grid_size(spec: ExperimentSpec) -> int:
    size = 1
    for v in spec.grid.values():
        size *= max(1, len(v))
    return size


@register_kind("quant.experiment")
def run_experiment(s: Session, raw: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    spec = ExperimentSpec(**raw)
    if _grid_size(spec) > 400:
        raise ValidationFailed("parameter grid larger than 400 combinations")
    sig = get_signal(spec.signal)
    w = load_window(
        s,
        spec.series_id,
        to_ms(spec.start) if spec.start else None,
        to_ms(spec.end) if spec.end else None,
        resolution=spec.resolution,
        min_bars=300,
    )
    bars = w.bars
    ppy = periods_per_year(w.resolution)
    snapshots = [w.snapshot.to_dict()]
    funding_per_bar = None
    funding_raw = None
    if spec.funding_series_id is not None:
        fser = get_series(s, spec.funding_series_id)
        if fser.kind != "funding":
            raise ValidationFailed("funding_series_id must reference a funding series")
        f = load_funding(s, spec.funding_series_id, int(bars.ts[0]), int(bars.ts[-1]))
        funding_per_bar = align_funding(bars, f.ts, f.rate)
        # last published rate at or before each bar's open time: the value the signal could know
        if len(f):
            idx = np.searchsorted(f.ts, bars.ts, side="right") - 1
            funding_raw = np.where(idx >= 0, f.rate[np.clip(idx, 0, len(f) - 1)], np.nan)
        else:
            funding_raw = np.full(len(bars), np.nan)
        from nexus.core.hashing import snapshot_hash

        snapshots.append(
            {
                "series_id": fser.id,
                "series_key": fser.key,
                "rows": len(f),
                "sha256": snapshot_hash(fser.key, f.ts, {"rate": f.rate}),
            }
        )
    elif sig.needs_funding:
        raise ValidationFailed(f"signal {sig.name} needs funding_series_id")
    costs = CostModel(spec.costs.commission_rate_per_fill, spec.costs.slippage_bps, spec.costs.include_funding)
    grid = expand_grid(spec.grid, sig) if spec.grid else [sig.validate(spec.params)]
    v = spec.validation
    result: dict[str, Any] = {
        "signal": sig.name,
        "family": sig.family,
        "grid_size": len(grid),
        "validation": v.method,
        "synthetic": w.synthetic,
    }
    if v.method == "walk_forward":
        wf = walk_forward(
            bars,
            sig,
            grid,
            costs,
            ppy,
            train_bars=v.train_bars,
            test_bars=v.test_bars,
            objective=v.objective,
            funding_per_bar=funding_per_bar,
            funding_raw=funding_raw,
        )
        assert all(f.selection_data_end < f.test_start for f in wf.folds)  # no test data in selection
        trials = max(len(grid), 1) * spec.lineage_trials
        oos_equity = np.exp(np.cumsum(wf.oos_net))
        result.update(
            {
                "folds": [jsonable(f) for f in wf.folds],
                "oos_metrics": wf.oos_metrics,
                "is_sharpe_mean": wf.is_sharpe_mean,
                "oos_sharpe_mean": wf.oos_sharpe_mean,
                "sharpe_degradation": wf.is_sharpe_mean - wf.oos_sharpe_mean,
                "dsr": deflated_sharpe(wf.oos_net, n_trials=trials),
                "pbo": wf.pbo,
                "parameter_frequency": wf.parameter_frequency,
                "equity": series_points(wf.oos_ts, oos_equity),
                "surface": wf.grid_results,
            }
        )
        chosen = wf.folds[-1].chosen
        net_for_ci = wf.oos_net
    else:
        if v.method == "holdout":
            cut = int(len(bars) * (1 - v.holdout_fraction))
            is_bars = bars.take(np.arange(cut))
            surface = parameter_surface(
                is_bars,
                sig,
                grid,
                costs,
                ppy,
                None if funding_per_bar is None else funding_per_bar[:cut],
                None if funding_raw is None else funding_raw[:cut],
            )
            chosen = max(surface, key=lambda x: x["sharpe"])["params"]
        else:
            chosen = grid[0]
            cut = 0
        signal = sig.compute(bars, chosen, funding_raw)
        bt = run_backtest(bars, signal, costs, ppy, funding_per_bar)
        test_net = bt.net[cut:]
        trials = max(len(grid), 1) * spec.lineage_trials
        result.update(
            {
                "metrics": bt.metrics,
                "in_sample_metrics": run_backtest(
                    bars.take(np.arange(cut)),
                    signal[:cut],
                    costs,
                    ppy,
                    None if funding_per_bar is None else funding_per_bar[:cut],
                ).metrics
                if cut > 10
                else None,
                "out_of_sample_metrics": run_backtest(
                    bars.take(np.arange(cut, len(bars))),
                    signal[cut:],
                    costs,
                    ppy,
                    None if funding_per_bar is None else funding_per_bar[cut:],
                ).metrics
                if cut
                else None,
                "holdout_start": int(bars.ts[cut]) if cut else None,
                "dsr": deflated_sharpe(test_net, n_trials=trials),
                "equity": series_points(bars.ts, np.exp(np.cumsum(bt.net))),
                "cost_sensitivity": cost_sensitivity(bars, signal, costs, ppy, spec.cost_multipliers, funding_per_bar),
                "breakdown": {
                    "gross": float(bt.gross.sum()),
                    "costs": float(bt.costs.sum()),
                    "funding": float(bt.funding.sum()),
                },
            }
        )
        net_for_ci = test_net
    result["chosen_params"] = chosen
    result["trials_counted"] = trials
    if spec.bootstrap and len(net_for_ci) >= 30:
        lo, hi = bootstrap_sharpe_ci(net_for_ci, n_boot=spec.bootstrap, seed=spec.seed)
        result["sharpe_ci_annualised"] = [lo * np.sqrt(ppy), hi * np.sqrt(ppy)]
    result["leakage_audit"] = leakage_audit(sig, bars, chosen, funding=funding_raw, cuts=6, seed=spec.seed)
    result["verdict"] = verdict(result)
    return jsonable(result), snapshots


def verdict(result: dict[str, Any]) -> dict[str, Any]:
    """Plain-language evidence summary; deliberately conservative."""
    dsr = (result.get("dsr") or {}).get("dsr")
    pbo = (result.get("pbo") or {}).get("pbo") if result.get("pbo") else None
    notes = []
    if dsr is not None and math.isfinite(dsr):
        notes.append(f"Deflated Sharpe probability {dsr:.2f} after {result['trials_counted']} trials")
    if pbo is not None:
        notes.append(f"probability of backtest overfitting {pbo:.2f}")
    if not result.get("leakage_audit", {}).get("passed", False):
        label = "invalid: leakage audit failed"
    elif dsr is not None and math.isfinite(dsr) and dsr >= 0.95 and (pbo is None or pbo < 0.3):
        label = "evidence of an edge in this sample (not a forecast)"
    elif dsr is not None and math.isfinite(dsr) and dsr >= 0.8:
        label = "weak evidence; likely noise after selection effects"
    else:
        label = "no evidence of an edge after accounting for selection"
    return {"label": label, "notes": notes, "status": "hypothesis"}


# --------------------------------------------------------------------------- persistence & versioning
def lineage_root(s: Session, exp: Experiment) -> str:
    root = exp
    seen = 0
    while root.parent_id and seen < 1000:
        parent = s.get(Experiment, root.parent_id)
        if parent is None:
            break
        root = parent
        seen += 1
    return root.id


def lineage_size(s: Session, root_id: str) -> int:
    return int(
        s.scalar(
            select(func.count())
            .select_from(Experiment)
            .where((Experiment.id == root_id) | (Experiment.manifest["lineage_root"].as_string() == root_id))
        )
        or 1
    )


def create(
    s: Session, kind: str, spec: dict[str, Any], owner_id: str | None, *, parent_id: str | None = None
) -> Experiment:
    version, root = 1, None
    if parent_id:
        parent = s.get(Experiment, parent_id)
        if parent is None:
            raise NotFound("parent experiment not found")
        if parent.owner_id != owner_id:
            raise PermissionDenied("you can only create versions of your own experiments (fork published ones)")
        version = parent.version + 1
        root = lineage_root(s, parent)
    exp = Experiment(
        owner_id=owner_id,
        kind=kind,
        name=str(spec.get("name", kind))[:200],
        version=version,
        parent_id=parent_id,
        params=spec,
        manifest={"lineage_root": root},
        status="queued",
    )
    s.add(exp)
    s.flush()
    if root is None:
        exp.manifest = {"lineage_root": exp.id}
    return exp


def execute_experiment(s: Session, exp: Experiment) -> Experiment:
    spec = dict(exp.params)
    if exp.kind == "quant.experiment":
        spec["lineage_trials"] = lineage_size(s, exp.manifest.get("lineage_root") or exp.id)
    out = execute(exp.kind, s, spec)
    exp.result = out["result"]
    exp.result_hash = out["result_hash"]
    exp.manifest = {
        **out["manifest"],
        "lineage_root": exp.manifest.get("lineage_root"),
        "manifest_hash": out["manifest_hash"],
    }
    exp.params = spec
    exp.status = "succeeded"
    exp.finished_at = now_ms()
    return exp


def experiment_out(e: Experiment, *, full: bool = True) -> dict[str, Any]:
    base = {
        "id": e.id,
        "kind": e.kind,
        "name": e.name,
        "version": e.version,
        "parent_id": e.parent_id,
        "status": e.status,
        "job_id": e.job_id,
        "created_at": e.created_at,
        "finished_at": e.finished_at,
        "result_hash": e.result_hash,
        "error": e.error,
        "owner_id": e.owner_id,
        "lineage_root": (e.manifest or {}).get("lineage_root"),
    }
    if full:
        base.update({"spec": e.params, "manifest": e.manifest, "result": e.result})
    else:
        r = e.result or {}
        base["summary"] = {
            "verdict": r.get("verdict"),
            "oos_metrics": r.get("oos_metrics"),
            "metrics": r.get("metrics"),
        }
    return base


def signals_catalogue() -> list[dict[str, Any]]:
    return [
        {
            "name": s.name,
            "family": s.family,
            "description": s.description,
            "needs_funding": s.needs_funding,
            "params": [p.__dict__ for p in s.params],
        }
        for s in REGISTRY.values()
    ]
