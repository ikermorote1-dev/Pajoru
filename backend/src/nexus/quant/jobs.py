"""Background jobs for the Quant Laboratory (experiments and notebooks)."""

from __future__ import annotations

from typing import Any

from nexus.core.errors import NexusError
from nexus.core.timeutil import now_ms
from nexus.db.models import Experiment
from nexus.jobs.queue import JobContext, job_handler
from nexus.quant import experiments
from nexus.quant import notebook as _notebook  # noqa: F401 - registers the notebook run kind


@job_handler("quant.run")
def run(ctx: JobContext) -> dict[str, Any]:
    exp_id = ctx.params["experiment_id"]
    ctx.progress(0.05, "running", force=True)
    try:
        with ctx.services.db.session() as s:
            exp = s.get_one(Experiment, exp_id)
            exp.status = "running"
        with ctx.services.db.session() as s:
            exp = s.get_one(Experiment, exp_id)
            experiments.execute_experiment(s, exp)
            out = {"experiment_id": exp.id, "result_hash": exp.result_hash}
    except Exception as exc:
        with ctx.services.db.session() as s:
            exp = s.get_one(Experiment, exp_id)
            exp.status = "failed"
            exp.error = exc.message if isinstance(exc, NexusError) else f"{type(exc).__name__}: {exc}"
            exp.finished_at = now_ms()
        raise
    from nexus.memory.indexer import index_experiment

    with ctx.services.db.session() as s:
        index_experiment(s, s.get_one(Experiment, exp_id))
    return out
