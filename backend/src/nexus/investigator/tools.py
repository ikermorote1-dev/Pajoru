"""Read-only analytics tools for agents, with an enforced permission table (System 05).

Each tool wraps a deterministic Pajoru service, records the result in the evidence ledger and
extracts the named values the report may cite. Agents can only call tools listed for them in
``PERMISSIONS``; a violation raises :class:`ToolPermissionError` and is recorded.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core.errors import NexusError, ToolPermissionError
from nexus.core.timeutil import DAY_MS, iso
from nexus.data.access import load_window
from nexus.db.models import Event
from nexus.dna import service as dna
from nexus.investigator.evidence import Evidence, Ledger
from nexus.risk import metrics as risk_metrics
from nexus.risk import service as risk

AGENTS: dict[str, str] = {
    "research_coordinator": "Plans the investigation, dispatches agents, merges findings, runs the verifier.",
    "data_investigator": "Checks coverage, gaps and quality of the data before anything is concluded.",
    "volatility_researcher": "Measures volatility level, clustering (GARCH) and regimes (HMM).",
    "correlation_analyst": "Measures co-movement between assets and how it changed.",
    "anomaly_investigator": "Finds statistically unusual returns, volume spikes and variance breaks.",
    "historical_researcher": "Matches anomalies with documented events from the Event database only.",
    "risk_analyst": "Quantifies drawdowns and tail risk (VaR / ES) over the window.",
    "report_generator": "Writes claims that cite evidence; has no data access of its own.",
}

PERMISSIONS: dict[str, frozenset[str]] = {
    "research_coordinator": frozenset(),
    "data_investigator": frozenset({"data.coverage"}),
    "volatility_researcher": frozenset({"dna.volatility", "dna.garch", "dna.regimes"}),
    "correlation_analyst": frozenset({"dna.correlation", "dna.rolling_correlation"}),
    "anomaly_investigator": frozenset({"dna.anomalies"}),
    "historical_researcher": frozenset({"events.near"}),
    "risk_analyst": frozenset({"risk.tail", "risk.drawdown"}),
    "report_generator": frozenset(),
}


@dataclass
class ToolGateway:
    session: Session
    ledger: Ledger
    violations: list[dict[str, Any]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def call(self, agent: str, tool: str, **params: Any) -> Evidence | None:
        if tool not in PERMISSIONS.get(agent, frozenset()):
            self.violations.append({"agent": agent, "tool": tool})
            raise ToolPermissionError(
                f"agent {agent} may not call {tool}", details={"allowed": sorted(PERMISSIONS.get(agent, frozenset()))}
            )
        fn = TOOLS[tool]
        try:
            ev = fn(self.session, self.ledger, agent, **params)
            self.calls.append(
                {"agent": agent, "tool": tool, "params": _short(params), "evidence": ev.id if ev else None, "ok": True}
            )
            return ev
        except NexusError as exc:
            self.calls.append(
                {
                    "agent": agent,
                    "tool": tool,
                    "params": _short(params),
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                }
            )
            return None


def _short(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if not isinstance(v, list) or len(v) <= 20}


def _pct(x: float | None) -> float | None:
    return None if x is None else round(100.0 * float(x), 2)


# --------------------------------------------------------------------------- tool implementations
def t_coverage(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    w = load_window(s, series_id, start, end, min_bars=2)
    q = w.series.quality or {}
    b = w.bars
    expected = (int(b.ts[-1]) - int(b.ts[0])) // max(1, int(np.median(np.diff(b.ts)))) + 1 if len(b) > 1 else len(b)
    missing = max(0, expected - len(b))
    return L.add(
        agent=agent,
        tool="data.coverage",
        params={"series_id": series_id},
        status="observed",
        method_id=None,
        summary=f"{w.series.symbol}: {len(b)} {w.resolution} bars from {iso(int(b.ts[0]))[:10]} to "
        f"{iso(int(b.ts[-1]))[:10]}, {missing} missing, quality score {q.get('score')}",
        values={
            "symbol": w.series.symbol,
            "bars": len(b),
            "start": iso(int(b.ts[0]))[:10],
            "end": iso(int(b.ts[-1]))[:10],
            "missing_bars": missing,
            "quality_score": q.get("score"),
            "synthetic": w.synthetic,
            "provider": w.series.provider,
        },
        data_snapshots=[w.snapshot.sha256],
    )


def t_volatility(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    res = dna.volatility(s, series_id, start, end, window=min(720, 200))
    v = res.value
    w = load_window(s, series_id, start, end)
    ann = v["annualised"]
    ewma_pts = v["ewma_annualised"]
    last_ewma = ewma_pts[-1][1] if ewma_pts else None
    return L.add(
        agent=agent,
        tool="dna.volatility",
        params={"series_id": series_id},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{w.series.symbol} annualised close-to-close volatility {_pct(ann['close_to_close'])}% "
        f"(Yang–Zhang {_pct(ann['yang_zhang'])}%); latest EWMA {_pct(last_ewma)}%",
        values={
            "symbol": w.series.symbol,
            "vol_close_to_close_pct": _pct(ann["close_to_close"]),
            "vol_yang_zhang_pct": _pct(ann["yang_zhang"]),
            "vol_parkinson_pct": _pct(ann["parkinson"]),
            "ewma_vol_last_pct": _pct(last_ewma),
            "returns": v["n_returns"],
        },
        data_snapshots=res.provenance.data_snapshots,
        limitations=res.provenance.limitations[:2],
    )


def t_garch(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    res = dna.garch(s, series_id, start, end)
    v = res.value
    sym = load_window(s, series_id, start, end).series.symbol
    return L.add(
        agent=agent,
        tool="dna.garch",
        params={"series_id": series_id},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{sym} GARCH(1,1): persistence {v['persistence']:.3f}, half-life "
        f"{(v['half_life_bars'] or float('nan')):.1f} bars, converged={v['converged']}",
        values={
            "symbol": sym,
            "persistence": round(v["persistence"], 4),
            "alpha": round(v["alpha"], 4),
            "beta": round(v["beta"], 4),
            "half_life_bars": None if v["half_life_bars"] is None else round(v["half_life_bars"], 2),
            "long_run_vol_pct": _pct(v["long_run_vol_annualised"]),
            "converged": v["converged"],
        },
        data_snapshots=res.provenance.data_snapshots,
        limitations=res.provenance.limitations[:2],
    )


def t_regimes(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    w = load_window(s, series_id, start, end)
    resolution = None if len(w.bars) <= 6000 else ("4h" if len(w.bars) <= 24_000 else "1d")
    res = dna.regimes(s, series_id, start, end, n_states=2, resolution=resolution)
    v = res.value
    states = {st["label"]: st for st in v["states"]}
    cur = v["current"]["filtered_probabilities"]
    turb = states.get("turbulent", {})
    calm = states.get("calm", {})
    return L.add(
        agent=agent,
        tool="dna.regimes",
        params={"series_id": series_id, "resolution": resolution},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{w.series.symbol}: two-state HMM; turbulent state volatility {_pct(turb.get('vol_annualised'))}% "
        f"vs calm {_pct(calm.get('vol_annualised'))}%; turbulent occupancy "
        f"{_pct(turb.get('occupancy'))}%; last filtered P(turbulent) {_pct(cur.get('turbulent'))}%",
        values={
            "symbol": w.series.symbol,
            "turbulent_vol_pct": _pct(turb.get("vol_annualised")),
            "calm_vol_pct": _pct(calm.get("vol_annualised")),
            "turbulent_occupancy_pct": _pct(turb.get("occupancy")),
            "p_turbulent_last_pct": _pct(cur.get("turbulent")),
            "segments": len(v["segments"]),
        },
        data_snapshots=res.provenance.data_snapshots,
        limitations=res.provenance.limitations[:3],
    )


def t_anomalies(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    res = dna.anomalies(s, series_id, start, end)
    v = res.value
    sym = load_window(s, series_id, start, end).series.symbol
    top = v["return_shocks"][:5]
    values: dict[str, Any] = {
        "symbol": sym,
        "return_shocks": v["counts"]["return_shocks"],
        "volume_spikes": v["counts"]["volume_spikes"],
        "variance_breaks": v["counts"]["variance_breaks"],
        "shock_times": [a["ts"] for a in top],
    }
    for i, a in enumerate(top, start=1):
        values[f"shock_{i}_date"] = iso(int(a["ts"]))[:10]
        values[f"shock_{i}_return_pct"] = _pct(a["value"])
        values[f"shock_{i}_sigma"] = round(a["score"], 1)
    desc = "; ".join(f"{iso(int(a['ts']))[:16]} {a['value']:+.2%} ({a['score']:.1f}σ)" for a in top[:3])
    return L.add(
        agent=agent,
        tool="dna.anomalies",
        params={"series_id": series_id},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{sym}: {values['return_shocks']} return shocks, {values['volume_spikes']} volume spikes, "
        f"{values['variance_breaks']} variance breaks. Largest: {desc or 'none'}",
        values=values,
        data_snapshots=res.provenance.data_snapshots,
    )


def t_correlation(
    s: Session, L: Ledger, agent: str, *, series_ids: list[int], start: int | None, end: int | None
) -> Evidence:
    res = dna.correlation(s, series_ids, start, end)
    v = res.value
    labels = v["labels"]
    M = np.array(v["matrix"], dtype=float)
    iu = np.triu_indices(len(labels), 1)
    values: dict[str, Any] = {
        "assets": labels,
        "mean_correlation": round(float(M[iu].mean()), 3),
        "observations": v["n_observations"],
    }
    pairs = sorted(((float(M[i, j]), labels[i], labels[j]) for i, j in zip(*iu, strict=True)), reverse=True)
    for rho, a, b in pairs[:6]:
        values[f"rho_{a}_{b}"] = round(rho, 3)
    return L.add(
        agent=agent,
        tool="dna.correlation",
        params={"series_ids": series_ids},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"Mean pairwise correlation {values['mean_correlation']:.2f} across {len(labels)} assets; "
        f"highest {pairs[0][1]}/{pairs[0][2]} {pairs[0][0]:.2f}",
        values=values,
        data_snapshots=res.provenance.data_snapshots,
    )


def t_rolling_corr(
    s: Session, L: Ledger, agent: str, *, a: int, b: int, start: int | None, end: int | None
) -> Evidence:
    res = dna.rolling_corr(s, a, b, start, end, window=168)
    v = res.value
    sa = load_window(s, a, start, end).series.symbol
    sb = load_window(s, b, start, end).series.symbol
    return L.add(
        agent=agent,
        tool="dna.rolling_correlation",
        params={"a": a, "b": b},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{sa}/{sb} 168-bar rolling correlation ranged {v['min']:.2f}–{v['max']:.2f}, last {v['last']:.2f}",
        values={
            "pair": f"{sa}/{sb}",
            "rolling_min": round(v["min"], 3),
            "rolling_max": round(v["max"], 3),
            "rolling_last": round(v["last"], 3),
        },
        data_snapshots=res.provenance.data_snapshots,
    )


def t_events_near(s: Session, L: Ledger, agent: str, *, times: list[int], window_days: float = 2.0) -> Evidence:
    """Documented events (origin = documented) within ± window of the given times."""
    matches: list[dict[str, Any]] = []
    for t in times[:20]:
        lo, hi = t - int(window_days * DAY_MS), t + int(window_days * DAY_MS)
        rows = s.scalars(
            select(Event)
            .where(Event.origin == "documented", Event.occurs_at >= lo, Event.occurs_at <= hi)
            .order_by(Event.occurs_at)
        )
        for e in rows:
            matches.append(
                {
                    "anomaly_date": iso(t)[:10],
                    "event": e.title,
                    "event_date": iso(e.occurs_at)[:10],
                    "category": e.category,
                    "source": e.source_name,
                    "verification": e.verification,
                    "days_apart": round((e.occurs_at - t) / DAY_MS, 2),
                }
            )
    values: dict[str, Any] = {
        "anomalies_checked": len(times[:20]),
        "matches": len(matches),
        "unmatched": len({m["anomaly_date"] for m in matches} ^ {iso(t)[:10] for t in times[:20]}),
    }
    for i, m in enumerate(matches[:5], start=1):
        values[f"match_{i}_event"] = m["event"]
        values[f"match_{i}_event_date"] = m["event_date"]
        values[f"match_{i}_anomaly_date"] = m["anomaly_date"]
    summary = f"{len(matches)} documented events within ±{window_days:g} days of {len(times[:20])} anomalies" + (
        f"; e.g. {matches[0]['event']} ({matches[0]['event_date']})"
        if matches
        else "; no documented cause found (cause: unknown)"
    )
    return L.add(
        agent=agent,
        tool="events.near",
        params={"window_days": window_days},
        status="observed",
        method_id=None,
        summary=summary,
        values={**values, "details": matches[:10]},
        limitations=[
            "Temporal proximity is not causation.",
            "Only events present in the Pajoru Event database are considered.",
        ],
    )


def t_tail(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    res = risk.series_tail_risk(s, series_id, start, end, level=0.99, window_bars=24)
    v = res.value
    t = v["tail"]
    sym = load_window(s, series_id, start, end).series.symbol
    worst = v["worst_windows"][0] if v["worst_windows"] else None
    values = {
        "symbol": sym,
        "var99_pct": _pct(t["historical_var"]),
        "es99_pct": _pct(t["historical_es"]),
        "cornish_fisher_var99_pct": _pct(t["cornish_fisher_var"]),
        "excess_kurtosis": round(t["excess_kurtosis"], 2),
    }
    if worst:
        values["worst_24bar_return_pct"] = _pct(worst["return"])
        values["worst_24bar_start"] = iso(int(worst["start"]))[:10]
    return L.add(
        agent=agent,
        tool="risk.tail",
        params={"series_id": series_id},
        status=res.status.value,
        method_id=res.provenance.method_id,
        summary=f"{sym}: 99% one-bar historical VaR {values['var99_pct']}%, ES {values['es99_pct']}%, "
        f"excess kurtosis {values['excess_kurtosis']}",
        values=values,
        data_snapshots=res.provenance.data_snapshots,
        limitations=res.provenance.limitations[:2],
    )


def t_drawdown(s: Session, L: Ledger, agent: str, *, series_id: int, start: int | None, end: int | None) -> Evidence:
    w = load_window(s, series_id, start, end, min_bars=3)
    rep = risk_metrics.drawdowns(w.bars.ts, w.bars.close)
    worst = rep.episodes[0] if rep.episodes else None
    values: dict[str, Any] = {
        "symbol": w.series.symbol,
        "max_drawdown_pct": _pct(rep.max_drawdown),
        "current_drawdown_pct": _pct(rep.current_drawdown),
        "time_under_water_pct": _pct(rep.time_under_water),
    }
    if worst:
        values["max_drawdown_peak"] = iso(worst.peak_ts)[:10]
        values["max_drawdown_trough"] = iso(worst.trough_ts)[:10]
        values["max_drawdown_recovered"] = worst.recovered
    return L.add(
        agent=agent,
        tool="risk.drawdown",
        params={"series_id": series_id},
        status="calculated",
        method_id="risk.drawdown",
        summary=f"{w.series.symbol}: maximum drawdown {values['max_drawdown_pct']}%"
        + (f" from {values['max_drawdown_peak']} to {values['max_drawdown_trough']}" if worst else ""),
        values=values,
        data_snapshots=[w.snapshot.sha256],
    )


TOOLS: dict[str, Callable[..., Evidence]] = {
    "data.coverage": t_coverage,
    "dna.volatility": t_volatility,
    "dna.garch": t_garch,
    "dna.regimes": t_regimes,
    "dna.anomalies": t_anomalies,
    "dna.correlation": t_correlation,
    "dna.rolling_correlation": t_rolling_corr,
    "events.near": t_events_near,
    "risk.tail": t_tail,
    "risk.drawdown": t_drawdown,
}
