"""Claim verifier — the hallucination safeguard of the AI Investigator (System 05, risk R03).

A claim passes only if:
1. it cites at least one evidence id that exists in the ledger;
2. every number in its text matches a value of the cited evidence (relative tolerance 2 %,
   with percent/fraction equivalence);
3. every date it mentions appears in, or lies within the data range of, the cited evidence;
4. every asset symbol it mentions belongs to the investigation;
5. it contains no forward-looking or advice language;
6. causal wording ("caused by", "due to", "triggered by"…) is backed by cited documented-event
   evidence; otherwise the claim must state the cause as unknown.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from nexus.investigator.evidence import Evidence, Ledger

NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_\-#])[-+−]?\d+(?:[.,]\d+)?(?:\s?%)?")
DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
FORWARD = re.compile(
    r"\b(will|shall)\s+(rise|fall|increase|decrease|go|reach|rally|crash|recover|continue|outperform|underperform)\b"
    r"|\bguarantee[sd]?\b|\bcertain to\b|\bprice target\b|\bgoing to (rise|fall|increase|drop)\b"
    r"|\b(should|must) (buy|sell|short|long)\b|\b(buy|sell) signal\b|\bexpected to (rise|fall|rally)\b",
    re.I,
)
CAUSAL = re.compile(r"\b(caused by|because of|due to|driven by|triggered by|as a result of|led to)\b", re.I)
UNKNOWN_CAUSE = re.compile(r"\b(cause (is |remains )?unknown|unknown cause|no documented (event|cause))\b", re.I)
SMALL_INTEGERS = {"0", "1", "2", "3"}  # ordinal-like words in prose ("two-state", "1 bar") are allowed


@dataclass
class ClaimCheck:
    verified: bool
    issues: list[str] = field(default_factory=list)
    numbers_checked: int = 0
    dates_checked: int = 0


def _evidence_numbers(evs: list[Evidence]) -> list[float]:
    out: list[float] = []

    def walk(v: Any) -> None:
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, int | float):
            if math.isfinite(float(v)):
                out.append(float(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(x)

    for e in evs:
        walk(e.values)
    return out


def _evidence_dates(evs: list[Evidence]) -> tuple[set[str], tuple[str, str] | None]:
    dates: set[str] = set()

    def walk(v: Any) -> None:
        if isinstance(v, str):
            for m in DATE_RE.finditer(v):
                dates.add(m.group(0))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(x)

    for e in evs:
        walk(e.values)
        walk(e.summary)
    span = (min(dates), max(dates)) if dates else None
    return dates, span


def _matches(x: float, candidates: list[float]) -> bool:
    for c in candidates:
        for cand in (c, c * 100.0, c / 100.0):
            if cand == 0 and x == 0:
                return True
            if cand != 0 and abs(x - cand) <= max(0.02 * abs(cand), 0.051 if abs(cand) >= 1 else 0.0051):
                return True
    return False


def verify_claim(
    claim: dict[str, Any],
    ledger: Ledger,
    *,
    assets: set[str],
    data_range: tuple[str, str] | None,
    all_symbols: set[str],
) -> ClaimCheck:
    text = str(claim.get("text", ""))
    ids = [str(i) for i in claim.get("evidence_ids", [])]
    check = ClaimCheck(verified=True)
    evs = [ev for ev in (ledger.get(i) for i in ids) if ev is not None]
    missing = [i for i in ids if ledger.get(i) is None]
    if not ids:
        check.issues.append("cites no evidence")
    if missing:
        check.issues.append(f"cites unknown evidence {missing}")
    if FORWARD.search(text):
        check.issues.append("forward-looking or advice language")
    has_event = any(e.tool == "events.near" and e.values.get("matches") for e in evs)
    if CAUSAL.search(text) and not UNKNOWN_CAUSE.search(text) and not has_event:
        check.issues.append("causal claim without cited documented-event evidence")
    # dates
    ev_dates, span = _evidence_dates(evs)
    text_wo_dates = text
    for m in DATE_RE.finditer(text):
        d = m.group(0)
        check.dates_checked += 1
        in_range = data_range is not None and data_range[0] <= d <= data_range[1]
        if d not in ev_dates and not (span and span[0] <= d <= span[1]) and not in_range:
            check.issues.append(f"date {d} not supported by cited evidence or data range")
        text_wo_dates = text_wo_dates.replace(d, " ")
    # numbers
    nums = _evidence_numbers(evs)
    for m in NUMBER_RE.finditer(text_wo_dates):
        raw = m.group(0).replace("−", "-").replace(",", ".").replace(" ", "")
        is_pct = raw.endswith("%")
        token = raw.rstrip("%")
        if not is_pct and token.lstrip("+-") in SMALL_INTEGERS:
            continue
        try:
            x = float(token)
        except ValueError:
            continue
        check.numbers_checked += 1
        if not _matches(x, nums):
            check.issues.append(f"number {raw} not found in cited evidence")
    # asset symbols
    for sym in all_symbols:
        if re.search(rf"(?<![A-Za-z0-9-]){re.escape(sym)}(?![A-Za-z0-9])", text) and sym not in assets:
            check.issues.append(f"mentions asset {sym} outside the investigation")
    check.verified = not check.issues
    return check


def verify_report(
    report: dict[str, Any],
    ledger: Ledger,
    *,
    assets: set[str],
    data_range: tuple[str, str] | None,
    all_symbols: set[str],
) -> dict[str, Any]:
    claims_out = []
    for c in report.get("claims", []):
        chk = verify_claim(c, ledger, assets=assets, data_range=data_range, all_symbols=all_symbols)
        claims_out.append(
            {
                **c,
                "verified": chk.verified,
                "issues": chk.issues,
                "numbers_checked": chk.numbers_checked,
                "dates_checked": chk.dates_checked,
            }
        )
    n = len(claims_out)
    ok = sum(1 for c in claims_out if c["verified"])
    return {
        **report,
        "claims": claims_out,
        "grounding": {
            "claims": n,
            "verified": ok,
            "rejected": n - ok,
            "score": ok / n if n else 0.0,
            "numbers_checked": sum(c["numbers_checked"] for c in claims_out),
        },
    }
