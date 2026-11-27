"""The eight agents of the AI Market Investigator and their orchestration (System 05).

Pipeline: Coordinator plans → Data Investigator → (Volatility, Correlation, Anomaly) →
Historical Researcher (documented events near the anomalies only) → Risk Analyst →
Report Generator (claims citing evidence ids) → Verifier → final report.

The planner and the report writer go through :class:`ProviderChain`; the offline provider
builds both deterministically, so the system works with no network and no key.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from nexus.core.errors import ValidationFailed
from nexus.core.timeutil import iso, to_ms
from nexus.data.registry import list_series
from nexus.investigator.evidence import Ledger
from nexus.investigator.llm import LLMRequest, ProviderChain
from nexus.investigator.tools import AGENTS, ToolGateway
from nexus.investigator.verifier import verify_report

INTENTS = ("volatility", "correlation", "anomaly", "risk", "event", "overview")
INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "volatility": ("volatil", "vol ", "garch", "regime", "turbulen", "calm", "variance", "cluster"),
    "correlation": ("correlat", "co-move", "comove", "relationship", "contagion", "network", "together", "lead"),
    "anomaly": ("anomal", "unusual", "shock", "spike", "crash", "jump", "outlier", "why ", "what happened"),
    "risk": ("risk", "drawdown", "var", "expected shortfall", "tail", "loss", "worst"),
    "event": ("event", "fomc", "halving", "news", "announcement", "fed", "etf", "merge"),
}
SYSTEM_PROMPT = (
    "You are part of NEXUS Ω, a financial research platform. You never predict prices or give advice. "
    "You only use facts present in the evidence provided, cite evidence ids for every claim, and say "
    "'cause unknown' when no documented event explains an observation."
)


@dataclass
class Plan:
    intent: list[str]
    series_ids: list[int]
    symbols: list[str]
    start: int | None
    end: int | None
    agents: list[str]
    notes: list[str] = field(default_factory=list)


def _classify(question: str) -> list[str]:
    q = question.lower()
    hits = [k for k, words in INTENT_KEYWORDS.items() if any(w in q for w in words)]
    return hits or ["overview"]


def _dates(question: str) -> tuple[int | None, int | None]:
    found = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
    if len(found) >= 2:
        return to_ms(found[0]), to_ms(found[1]) + 86_399_000
    if len(found) == 1:
        t = to_ms(found[0])
        return t - 30 * 86_400_000, t + 30 * 86_400_000
    return None, None


def plan_question(s: Session, question: str, series_ids: list[int] | None, start: int | None, end: int | None) -> Plan:
    available = [x for x in list_series(s, kind="ohlcv")]
    by_id = {x.id: x for x in available}
    chosen: list[int] = []
    notes: list[str] = []
    if series_ids:
        for sid in series_ids:
            if sid not in by_id:
                raise ValidationFailed(f"series {sid} not found")
        chosen = list(series_ids)
    else:
        q = question.upper()
        for x in available:
            base = (x.base_asset or x.symbol).upper()
            if re.search(rf"(?<![A-Z0-9]){re.escape(base)}(?![A-Z0-9])", q) or x.symbol.upper() in q:
                chosen.append(x.id)
        if not chosen and available:
            chosen = [available[0].id]
            notes.append(f"no asset named in the question; defaulted to {available[0].symbol}")
    if not chosen:
        raise ValidationFailed("no data available: ingest a series first")
    # prefer one series per symbol (highest resolution available first)
    seen: dict[str, int] = {}
    for sid in chosen:
        sym = by_id[sid].symbol
        seen.setdefault(sym, sid)
    chosen = list(seen.values())[:6]
    if len({by_id[c].synthetic for c in chosen}) > 1:
        chosen = [c for c in chosen if not by_id[c].synthetic]
        notes.append("synthetic series dropped: real and synthetic data are never mixed")
    qs, qe = _dates(question)
    start = start if start is not None else qs
    end = end if end is not None else qe
    intent = _classify(question)
    agents = agents_for(intent, len(chosen))
    return Plan(
        intent=intent,
        series_ids=chosen,
        symbols=[by_id[c].symbol for c in chosen],
        start=start,
        end=end,
        agents=agents,
        notes=notes,
    )


def agents_for(intent: list[str], n_series: int) -> list[str]:
    agents = ["data_investigator"]
    if {"volatility", "overview", "anomaly"} & set(intent):
        agents.append("volatility_researcher")
    if n_series > 1:
        agents.append("correlation_analyst")
    agents += ["anomaly_investigator", "historical_researcher"]
    if {"risk", "overview", "anomaly", "volatility"} & set(intent):
        agents.append("risk_analyst")
    agents.append("report_generator")
    return agents


def _validate_plan(data: dict[str, Any]) -> None:
    if not isinstance(data.get("intent"), list) or not set(data["intent"]) <= set(INTENTS):
        raise ValidationFailed("planner returned an unknown intent")


PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "array", "items": {"type": "string", "enum": list(INTENTS)}},
        "focus": {"type": "string"},
    },
    "required": ["intent", "focus"],
    "additionalProperties": False,
}

REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                    "kind": {
                        "type": "string",
                        "enum": ["observation", "calculation", "estimate", "hypothesis", "unknown"],
                    },
                },
                "required": ["text", "evidence_ids", "kind"],
                "additionalProperties": False,
            },
        },
        "open_questions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "summary", "claims", "open_questions"],
    "additionalProperties": False,
}


def _validate_report(data: dict[str, Any]) -> None:
    if not isinstance(data.get("claims"), list) or not data["claims"]:
        raise ValidationFailed("report has no claims")
    for c in data["claims"]:
        if not isinstance(c, dict) or "text" not in c or "evidence_ids" not in c:
            raise ValidationFailed("malformed claim")


def deterministic_report(question: str, plan: Plan, ledger: Ledger) -> dict[str, Any]:
    """Offline report writer: one claim per evidence item, wording built from verified values only."""
    claims: list[dict[str, Any]] = []
    kind_of = {"observed": "observation", "calculated": "calculation", "estimated": "estimate", "simulated": "estimate"}
    for ev in ledger:
        v = ev.values
        kind = kind_of.get(ev.status, "calculation")
        if ev.tool == "data.coverage":
            text = (
                f"{v['symbol']} has {v['bars']} bars between {v['start']} and {v['end']} with "
                f"{v['missing_bars']} missing bars (quality score {v['quality_score']})."
            )
            if v.get("synthetic"):
                text += " This series is synthetic, not market data."
        elif ev.tool == "dna.volatility":
            text = (
                f"{v['symbol']} annualised close-to-close volatility was {v['vol_close_to_close_pct']}% "
                f"(Yang–Zhang {v['vol_yang_zhang_pct']}%); the latest EWMA estimate is {v['ewma_vol_last_pct']}%."
            )
        elif ev.tool == "dna.garch":
            hl = v["half_life_bars"]
            text = f"Volatility of {v['symbol']} clusters: GARCH persistence is {v['persistence']} " + (
                f"with a shock half-life of {hl} bars." if hl is not None else "(near-integrated)."
            )
        elif ev.tool == "dna.regimes":
            text = (
                f"A two-state regime model for {v['symbol']} separates a turbulent state "
                f"({v['turbulent_vol_pct']}% annualised volatility, {v['turbulent_occupancy_pct']}% of the "
                f"window) from a calm state ({v['calm_vol_pct']}%); the last filtered probability of the "
                f"turbulent state is {v['p_turbulent_last_pct']}%."
            )
        elif ev.tool == "dna.anomalies":
            text = (
                f"{v['symbol']} shows {v['return_shocks']} return shocks, {v['volume_spikes']} volume spikes "
                f"and {v['variance_breaks']} variance breaks."
            )
            if "shock_1_date" in v:
                text += (
                    f" The largest return shock was {v['shock_1_return_pct']}% on {v['shock_1_date']} "
                    f"({v['shock_1_sigma']}σ)."
                )
        elif ev.tool == "dna.correlation":
            text = f"Mean pairwise correlation across {', '.join(v['assets'])} was {v['mean_correlation']}."
        elif ev.tool == "dna.rolling_correlation":
            text = (
                f"The {v['window_bars']}-bar rolling correlation of {v['pair']} ranged from {v['rolling_min']} "
                f"to {v['rolling_max']}, ending at {v['rolling_last']}."
            )
        elif ev.tool == "events.near":
            if v["matches"]:
                n = v["matches"]
                text = (
                    f"{n} documented {'event lies' if n == 1 else 'events lie'} within the search window of the "
                    f"anomalies, for example '{v['match_1_event']}' on {v['match_1_event_date']}; proximity in time "
                    f"does not establish cause."
                )
            else:
                text = "No documented event lies near the anomalies: the cause is unknown."
                kind = "unknown"
        elif ev.tool == "risk.tail":
            text = (
                f"For {v['symbol']}, the {v['confidence_pct']}% one-bar historical VaR is {v['var99_pct']}% and "
                f"the expected shortfall is {v['es99_pct']}% (excess kurtosis {v['excess_kurtosis']})."
            )
        elif ev.tool == "risk.drawdown":
            text = f"The maximum drawdown of {v['symbol']} in the window was {v['max_drawdown_pct']}%"
            text += (
                f", from {v['max_drawdown_peak']} to {v['max_drawdown_trough']}." if "max_drawdown_peak" in v else "."
            )
        else:
            continue
        claims.append({"text": text, "evidence_ids": [ev.id], "kind": kind})
    span = ""
    cov = [e for e in ledger if e.tool == "data.coverage"]
    if cov:
        span = f" ({cov[0].values['start']} to {cov[0].values['end']})"
    open_q = (
        ["Which documented events, if any, explain the largest shocks?"]
        if any(e.tool == "events.near" and not e.values.get("matches") for e in ledger)
        else []
    )
    return {
        "title": f"Investigation: {', '.join(plan.symbols)}{span}",
        "summary": f"Evidence-based answer to: {question.strip()[:300]}",
        "claims": claims,
        "open_questions": open_q,
    }


def run_pipeline(
    s: Session,
    chain: ProviderChain,
    question: str,
    *,
    series_ids: list[int] | None = None,
    start: int | None = None,
    end: int | None = None,
    investigation_id: str | None = None,
) -> dict[str, Any]:
    plan = plan_question(s, question, series_ids, start, end)
    ledger = Ledger()
    gw = ToolGateway(s, ledger)
    trace: list[dict[str, Any]] = [
        {
            "agent": "research_coordinator",
            "action": "plan",
            "intent": plan.intent,
            "assets": plan.symbols,
            "agents": plan.agents,
            "notes": plan.notes,
        }
    ]
    # LLM refinement of the intent (validated against the enum); it can add analyses, never facts
    plan_resp = chain.complete(
        LLMRequest(
            agent="research_coordinator",
            system=SYSTEM_PROMPT,
            prompt=f"Question: {question}\nClassify the research intents from {list(INTENTS)} and state the focus.",
            schema=PLAN_SCHEMA,
            max_tokens=1024,
            deterministic=lambda: {"intent": plan.intent, "focus": question[:200]},
            validate=_validate_plan,
        ),
        investigation_id=investigation_id,
    )
    merged = sorted(set(plan.intent) | set(plan_resp.data.get("intent", [])))
    plan.intent = merged
    plan.agents = agents_for(merged, len(plan.series_ids))
    trace.append(
        {
            "agent": "research_coordinator",
            "action": "intent",
            "provider": plan_resp.provider,
            "model": plan_resp.model,
            "intent": merged,
            "agents": plan.agents,
        }
    )
    a, b = plan.start, plan.end
    for sid in plan.series_ids:
        gw.call("data_investigator", "data.coverage", series_id=sid, start=a, end=b)
    if "volatility_researcher" in plan.agents:
        for sid in plan.series_ids[:3]:
            gw.call("volatility_researcher", "dna.volatility", series_id=sid, start=a, end=b)
            gw.call("volatility_researcher", "dna.garch", series_id=sid, start=a, end=b)
            gw.call("volatility_researcher", "dna.regimes", series_id=sid, start=a, end=b)
    if "correlation_analyst" in plan.agents and len(plan.series_ids) > 1:
        gw.call("correlation_analyst", "dna.correlation", series_ids=plan.series_ids, start=a, end=b)
        gw.call(
            "correlation_analyst", "dna.rolling_correlation", a=plan.series_ids[0], b=plan.series_ids[1], start=a, end=b
        )
    shock_times: list[int] = []
    for sid in plan.series_ids[:3]:
        ev = gw.call("anomaly_investigator", "dna.anomalies", series_id=sid, start=a, end=b)
        if ev is not None:
            shock_times += [int(t) for t in ev.values.get("shock_times", [])]
    gw.call("historical_researcher", "events.near", times=sorted(set(shock_times)), window_days=2.0)
    if "risk_analyst" in plan.agents:
        for sid in plan.series_ids[:3]:
            gw.call("risk_analyst", "risk.tail", series_id=sid, start=a, end=b)
            gw.call("risk_analyst", "risk.drawdown", series_id=sid, start=a, end=b)
    # enrich values used in prose so the verifier can check them
    for ev in ledger:
        if ev.tool == "risk.tail":
            ev.values["confidence_pct"] = 99
        if ev.tool == "dna.rolling_correlation":
            ev.values["window_bars"] = 168

    evidence_digest = "\n".join(f"[{e.id}] ({e.status}) {e.summary} VALUES={e.values}" for e in ledger)
    report_resp = chain.complete(
        LLMRequest(
            agent="report_generator",
            system=SYSTEM_PROMPT,
            prompt=(
                f"Question: {question}\n\nEvidence ledger:\n{evidence_digest}\n\n"
                "Write a report. Every claim must cite evidence ids and use only numbers and dates that appear "
                "in the cited evidence. No predictions, no advice. If no documented event explains a move, "
                "write that the cause is unknown."
            ),
            schema=REPORT_SCHEMA,
            max_tokens=16_000,
            deterministic=lambda: deterministic_report(question, plan, ledger),
            validate=_validate_report,
        ),
        investigation_id=investigation_id,
    )
    trace.append(
        {
            "agent": "report_generator",
            "action": "write",
            "provider": report_resp.provider,
            "model": report_resp.model,
            "attempts": report_resp.attempts,
        }
    )

    all_symbols = {x.symbol for x in list_series(s, kind="ohlcv")} | {
        (x.base_asset or "").upper() for x in list_series(s, kind="ohlcv") if x.base_asset
    }
    all_symbols.discard("")
    assets = set(plan.symbols) | {
        (x.base_asset or "").upper() for x in list_series(s, kind="ohlcv") if x.symbol in plan.symbols
    }
    cov = [e.values for e in ledger if e.tool == "data.coverage"]
    data_range = (min(c["start"] for c in cov), max(c["end"] for c in cov)) if cov else None
    verified = verify_report(report_resp.data, ledger, assets=assets, data_range=data_range, all_symbols=all_symbols)
    trace.append({"agent": "research_coordinator", "action": "verify", **verified["grounding"]})
    return {
        "question": question,
        "plan": {
            "intent": plan.intent,
            "assets": plan.symbols,
            "series_ids": plan.series_ids,
            "start": iso(plan.start) if plan.start else None,
            "end": iso(plan.end) if plan.end else None,
            "agents": plan.agents,
            "notes": plan.notes,
        },
        "agents": AGENTS,
        "evidence": ledger.to_list(),
        "tool_calls": gw.calls,
        "permission_violations": gw.violations,
        "report": verified,
        "trace": trace,
        "llm": {
            "planner": plan_resp.provider,
            "writer": report_resp.provider,
            "writer_model": report_resp.model,
            "cost_usd": plan_resp.cost_usd + report_resp.cost_usd,
            "tokens": plan_resp.input_tokens
            + plan_resp.output_tokens
            + report_resp.input_tokens
            + report_resp.output_tokens,
        },
        "status_legend": "claims carry kinds: observation | calculation | estimate | hypothesis | unknown",
    }
