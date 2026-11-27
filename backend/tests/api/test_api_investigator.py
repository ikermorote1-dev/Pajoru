"""End-to-end AI Investigator through the API with the offline provider (no network)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from nexus.core.errors import ToolPermissionError
from nexus.db.models import LLMCall
from nexus.events.seed import seed_events
from nexus.investigator.evidence import Ledger
from nexus.investigator.tools import ToolGateway

from .conftest import Ctx


def test_investigation_end_to_end(api: Ctx) -> None:
    seed_events(api.services)
    body = {
        "question": "Why was SYN-BTC volatile and how did it move with SYN-ETH?",
        "series_ids": [api.series["SYN-BTC"], api.series["SYN-ETH"]],
    }
    ref = api.post("/api/v1/investigations", json=body).json()
    api.drain()
    job = api.get(ref["poll"]).json()
    assert job["status"] == "succeeded", job
    inv = api.get(f"/api/v1/investigations/{ref['id']}").json()
    res = inv["result"]
    tools = {e["tool"] for e in res["evidence"]}
    assert {
        "data.coverage",
        "dna.volatility",
        "dna.garch",
        "dna.regimes",
        "dna.correlation",
        "dna.anomalies",
        "events.near",
        "risk.tail",
        "risk.drawdown",
    } <= tools
    report = res["report"]
    assert report["claims"] and all(c["evidence_ids"] for c in report["claims"])
    g = report["grounding"]
    assert g["score"] == 1.0, [c for c in report["claims"] if not c["verified"]]
    assert g["numbers_checked"] > 10
    assert res["permission_violations"] == []
    assert res["llm"]["writer"] == "offline" and res["llm"]["cost_usd"] == 0.0
    assert inv["grounding_score"] == 1.0
    # every agent in the plan left a trace or evidence
    agents_with_evidence = {e["agent"] for e in res["evidence"]}
    assert {
        "data_investigator",
        "volatility_researcher",
        "correlation_analyst",
        "anomaly_investigator",
        "historical_researcher",
        "risk_analyst",
    } <= agents_with_evidence
    with api.services.db.session() as s:
        assert (
            s.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.investigation_id == ref["id"])) == 2
        )  # planner + writer recorded
    # the report is searchable in Market Memory
    hits = api.get("/api/v1/memory/search", params={"q": "volatility SYN-BTC investigation"}).json()["items"]
    assert any(h["source_id"] == ref["id"] for h in hits)


def test_agents_catalogue(api: Ctx) -> None:
    items = api.get("/api/v1/investigations/agents").json()["items"]
    assert len(items) == 8
    # A static catalogue with no user data: readable with the read scope alone.
    assert api.get("/api/v1/investigations/agents", who="viewer").json()["items"] == items
    assert next(i for i in items if i["agent"] == "report_generator")["tools"] == []


def test_permission_violation_raises(api: Ctx) -> None:
    with api.services.db.session() as s:
        gw = ToolGateway(s, Ledger())
        with pytest.raises(ToolPermissionError):
            gw.call("report_generator", "dna.volatility", series_id=api.series["SYN-BTC"], start=None, end=None)
        with pytest.raises(ToolPermissionError):
            gw.call("risk_analyst", "dna.anomalies", series_id=api.series["SYN-BTC"], start=None, end=None)
        assert len(gw.violations) == 2


def test_llm_usage_requires_admin(api: Ctx) -> None:
    assert api.get("/api/v1/investigations/llm-usage").status_code == 403
    assert "items" in api.get("/api/v1/investigations/llm-usage", "admin").json()
