"""Evidence ledger: every fact an agent may cite, with provenance (System 05)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from nexus.core.timeutil import now_ms


@dataclass
class Evidence:
    id: str
    agent: str
    tool: str
    params: dict[str, Any]
    status: str  # epistemic status of the underlying result
    method_id: str | None
    summary: str
    values: dict[str, Any]  # named facts: numbers, ISO dates, symbols
    data_snapshots: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    created_at: int = field(default_factory=now_ms)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Ledger:
    def __init__(self) -> None:
        self._items: list[Evidence] = []

    def add(
        self,
        *,
        agent: str,
        tool: str,
        params: dict[str, Any],
        status: str,
        method_id: str | None,
        summary: str,
        values: dict[str, Any],
        data_snapshots: list[str] | None = None,
        limitations: list[str] | None = None,
    ) -> Evidence:
        ev = Evidence(
            id=f"E{len(self._items) + 1}",
            agent=agent,
            tool=tool,
            params=params,
            status=status,
            method_id=method_id,
            summary=summary,
            values=values,
            data_snapshots=data_snapshots or [],
            limitations=limitations or [],
        )
        self._items.append(ev)
        return ev

    def get(self, evidence_id: str) -> Evidence | None:
        return next((e for e in self._items if e.id == evidence_id), None)

    def by_agent(self, agent: str) -> list[Evidence]:
        return [e for e in self._items if e.agent == agent]

    def by_tool(self, tool: str) -> list[Evidence]:
        return [e for e in self._items if e.tool == tool]

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def to_list(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self._items]
