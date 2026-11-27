"""Automatic indexing of finished research artefacts into Market Memory (System 09)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.db.models import Experiment, Investigation, MemoryItem


def _upsert(
    s: Session,
    *,
    owner_id: str | None,
    kind: str,
    source_kind: str,
    source_id: str,
    title: str,
    body: str,
    tags: list[str],
    links: list[dict[str, Any]],
) -> MemoryItem:
    item = s.scalar(select(MemoryItem).where(MemoryItem.source_kind == source_kind, MemoryItem.source_id == source_id))
    if item is None:
        item = MemoryItem(owner_id=owner_id, kind=kind, source_kind=source_kind, source_id=source_id)
        s.add(item)
    item.title, item.body, item.tags, item.links = title[:300], body, sorted(set(tags)), links
    s.flush()
    return item


def _fmt(v: Any, pct: bool = False) -> str:
    if v is None:
        return "n/a"
    try:
        return f"{float(v):.2%}" if pct else f"{float(v):.3g}"
    except (TypeError, ValueError):
        return str(v)


def index_experiment(s: Session, exp: Experiment) -> MemoryItem | None:
    if exp.status != "succeeded" or not exp.result:
        return None
    r = exp.result
    spec = exp.params or {}
    lines = [f"{exp.kind} '{exp.name}' version {exp.version}."]
    if spec.get("hypothesis"):
        lines.append(f"Hypothesis: {spec['hypothesis']}")
    if exp.kind == "quant.experiment":
        m = r.get("oos_metrics") or r.get("metrics") or {}
        verdict = (r.get("verdict") or {}).get("label", "")
        lines.append(
            f"Signal {r.get('signal')} ({r.get('family')}), validation {r.get('validation')}, "
            f"{r.get('trials_counted')} trials counted."
        )
        lines.append(
            f"Sharpe {_fmt(m.get('sharpe'))}, max drawdown {_fmt(m.get('max_drawdown'), True)}, "
            f"annual return {_fmt(m.get('annual_return'), True)}."
        )
        dsr = (r.get("dsr") or {}).get("dsr")
        lines.append(f"Deflated Sharpe probability {_fmt(dsr)}. Verdict: {verdict}.")
        tags = ["experiment", str(r.get("signal")), str(r.get("family")), str(r.get("validation"))]
    elif exp.kind == "quant.notebook":
        n_cells = len(r.get("cells", []))
        lines.append(f"Notebook with {n_cells} cells.")
        lines.extend(c.get("text", "")[:500] for c in r.get("cells", []) if c.get("type") == "markdown")
        tags = ["notebook"]
    else:
        lines.append(str(r.get("summary", ""))[:2000])
        tags = [exp.kind.split(".")[0], "simulation" if "butterfly" in exp.kind else exp.kind]
    links = [{"type": "experiment", "id": exp.id}] + [
        {"type": "data_snapshot", "id": d.get("sha256"), "series_id": d.get("series_id")}
        for d in (exp.manifest or {}).get("data", [])[:10]
    ]
    return _upsert(
        s,
        owner_id=exp.owner_id,
        kind="simulation" if "butterfly" in exp.kind else "experiment",
        source_kind="experiment",
        source_id=exp.id,
        title=f"{exp.name} (v{exp.version})",
        body="\n".join(lines),
        tags=tags,
        links=links,
    )


def index_investigation(s: Session, inv: Investigation) -> MemoryItem | None:
    if inv.status != "succeeded" or not inv.result:
        return None
    report = inv.result.get("report", {})
    claims = [c.get("text", "") for c in report.get("claims", []) if c.get("verified")]
    body = f"Question: {inv.question}\n" + "\n".join(claims[:40])
    links = [{"type": "investigation", "id": inv.id}] + [
        {"type": "evidence", "id": e.get("id"), "tool": e.get("tool")} for e in inv.result.get("evidence", [])[:30]
    ]
    return _upsert(
        s,
        owner_id=inv.owner_id,
        kind="report",
        source_kind="investigation",
        source_id=inv.id,
        title=report.get("title") or inv.question[:200],
        body=body,
        tags=["investigation", *report.get("topics", [])],
        links=links,
    )
