"""OpenAPI contract snapshot: operations and their required inputs (breaking-change guard).

Regenerate after an intentional, documented API change:
    python -m nexus.tools.openapi_contract > tests/contract/openapi_contract.json
"""

from __future__ import annotations

import json
import sys
from typing import Any

from nexus.api.app import create_app
from nexus.config import Settings


def _resolve(schema: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if ref:
        name = ref.rsplit("/", 1)[-1]
        return dict(spec.get("components", {}).get("schemas", {}).get(name, {}))
    return schema


def contract(spec: dict[str, Any]) -> dict[str, Any]:
    ops: dict[str, Any] = {}
    for path, methods in spec.get("paths", {}).items():
        for method, op in methods.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            required_params = sorted(p["name"] for p in op.get("parameters", []) if p.get("required"))
            body = op.get("requestBody", {}).get("content", {})
            required_body: list[str] = []
            for media in body.values():
                schema = _resolve(media.get("schema", {}), spec)
                required_body = sorted(schema.get("required", []))
            ops[f"{method.upper()} {path}"] = {"required_params": required_params, "required_body": required_body}
    return {"openapi": spec.get("openapi"), "operations": dict(sorted(ops.items()))}


def current_contract() -> dict[str, Any]:
    app = create_app(Settings(env="test", database_url="sqlite://", embedded_worker=False, log_json=False))
    return contract(app.openapi())


if __name__ == "__main__":
    json.dump(current_contract(), sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
