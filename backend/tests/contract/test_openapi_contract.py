"""API contract test (acceptance F-1): no operation removed, no new required input added."""

from __future__ import annotations

import json
from pathlib import Path

from nexus.tools.openapi_contract import current_contract

SNAPSHOT = Path(__file__).parent / "openapi_contract.json"


def test_no_breaking_changes() -> None:
    old = json.loads(SNAPSHOT.read_text())["operations"]
    new = current_contract()["operations"]
    removed = sorted(set(old) - set(new))
    assert not removed, f"operations removed (breaking): {removed}"
    breaking = []
    for op, spec in old.items():
        added_params = set(new[op]["required_params"]) - set(spec["required_params"])
        added_body = set(new[op]["required_body"]) - set(spec["required_body"])
        if added_params or added_body:
            breaking.append((op, sorted(added_params), sorted(added_body)))
    assert not breaking, f"new required inputs (breaking): {breaking}"


def test_every_operation_is_versioned_and_documented() -> None:
    from nexus.api.app import create_app
    from nexus.config import Settings

    spec = create_app(Settings(env="test", database_url="sqlite://", embedded_worker=False)).openapi()
    for path, methods in spec["paths"].items():
        assert path.startswith("/api/v1/"), path
        for method, op in methods.items():
            assert op.get("summary"), f"{method.upper()} {path} has no summary"
