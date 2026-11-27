"""Health, version, methodology registry and Prometheus metrics."""

from __future__ import annotations

import platform
from typing import Any

import numpy as np
import scipy
from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from nexus import __version__
from nexus.api.deps import ServicesDep
from nexus.core.epistemics import STATUS_MEANING, method_cards

router = APIRouter(tags=["meta"])


@router.get("/health", summary="Liveness and dependency health")
def health(services: ServicesDep) -> dict[str, Any]:
    db_ok = services.db.ping()
    return {"status": "ok" if db_ok else "degraded", "database": db_ok, "version": __version__}


@router.get("/version", summary="Engine and runtime versions (recorded in reproducibility manifests)")
def version() -> dict[str, str]:
    return {
        "nexus": __version__,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
    }


@router.get("/methods", summary="Methodology cards for every analytical method")
def methods() -> dict[str, Any]:
    return {
        "statuses": {k.value: v for k, v in STATUS_MEANING.items()},
        "methods": [c.model_dump(mode="json") for c in method_cards()],
    }


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request) -> Response:
    registry = request.app.state.metrics.registry
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
