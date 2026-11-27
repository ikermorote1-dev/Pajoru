"""API tests for the Quant Laboratory (System 08) and Market Memory (System 09)."""

from __future__ import annotations

from typing import Any

from .conftest import Ctx


def _spec(api: Ctx, **over: Any) -> dict[str, Any]:
    spec = {
        "name": "BTC MA crossover",
        "hypothesis": "Trend following on hourly bars survives costs",
        "series_id": api.series["SYN-BTC"],
        "signal": "ma_crossover",
        "grid": {"fast": [12, 24], "slow": [96, 168]},
        "validation": {"method": "walk_forward", "train_bars": 1500, "test_bars": 500},
        "bootstrap": 100,
    }
    spec.update(over)
    return spec


class TestQuant:
    def test_signal_catalogue_and_audit(self, api: Ctx) -> None:
        items = api.get("/api/v1/quant/signals").json()["items"]
        assert {"ma_crossover", "tsmom", "donchian", "zscore_reversion", "vol_target_trend", "funding_carry"} <= {
            i["name"] for i in items
        }
        audit = api.get("/api/v1/quant/signals/tsmom/leakage-audit", params={"series_id": api.series["SYN-BTC"]})
        assert audit.json()["value"]["passed"] is True

    def test_experiment_versioning_and_reproducibility(self, api: Ctx) -> None:
        r = api.post("/api/v1/quant/experiments", json={"spec": _spec(api), "run_async": False})
        assert r.status_code == 200, r.text
        v1 = r.json()
        res = v1["result"]
        assert res["leakage_audit"]["passed"] and len(res["folds"]) >= 2
        assert all(f["selection_data_end"] < f["test_start"] for f in res["folds"])
        assert res["verdict"]["status"] == "hypothesis"
        assert v1["manifest"]["data"][0]["sha256"] and v1["result_hash"]
        # version 2 counts both lineage members as trials
        r2 = api.post(
            "/api/v1/quant/experiments", json={"spec": _spec(api, name="v2"), "parent_id": v1["id"], "run_async": False}
        ).json()
        assert r2["version"] == 2 and r2["result"]["trials_counted"] == 4 * 2
        lineage = api.get(f"/api/v1/quant/experiments/{r2['id']}/lineage").json()
        assert lineage["trials"] == 2 and lineage["root"] == v1["id"]
        rerun = api.post(f"/api/v1/quant/experiments/{v1['id']}/rerun").json()
        assert rerun["status"] == "reproduced"

    def test_holdout_with_funding(self, api: Ctx) -> None:
        spec = _spec(
            api,
            signal="funding_carry",
            grid={},
            params={"threshold": 0.0001},
            funding_series_id=api.series["SYN-BTC-funding"],
            validation={"method": "holdout"},
        )
        out = api.post("/api/v1/quant/experiments", json={"spec": spec, "run_async": False}).json()
        assert out["result"]["out_of_sample_metrics"] is not None
        assert len(out["result"]["cost_sensitivity"]) == 4
        assert len(out["manifest"]["data"]) == 2  # price + funding snapshots

    def test_async_experiment_and_memory_indexing(self, api: Ctx) -> None:
        ref = api.post(
            "/api/v1/quant/experiments", json={"spec": _spec(api, name="Async donchian", signal="donchian", grid={})}
        ).json()
        api.drain()
        job = api.get(ref["poll"]).json()
        assert job["status"] == "succeeded", job
        hits = api.get("/api/v1/memory/search", params={"q": "donchian"}).json()["items"]
        assert hits and hits[0]["source_id"] == ref["id"]

    def test_notebook(self, api: Ctx) -> None:
        nb = {
            "name": "Volatility notebook",
            "cells": [
                {"type": "markdown", "text": "Does BTC volatility cluster?"},
                {"type": "analysis", "analysis": "dna.garch", "args": {"series_id": api.series["SYN-BTC"]}},
                {"type": "analysis", "analysis": "dna.regimes", "args": {"series_id": api.series["SYN-BTC"]}},
            ],
        }
        ref = api.post("/api/v1/quant/notebooks", json={"spec": nb}).json()
        api.drain()
        exp = api.get(f"/api/v1/quant/experiments/{ref['id']}").json()
        cells = exp["result"]["cells"]
        assert [c["type"] for c in cells] == ["markdown", "analysis", "analysis"]
        assert all(c.get("ok", True) for c in cells)
        assert exp["manifest"]["data"]

    def test_notebook_rejects_unknown_analysis(self, api: Ctx) -> None:
        nb = {"name": "bad", "cells": [{"type": "analysis", "analysis": "os.system", "args": {}}]}
        ref = api.post("/api/v1/quant/notebooks", json={"spec": nb}).json()
        api.drain()
        assert api.get(ref["poll"]).json()["status"] == "failed"

    def test_experiments_are_private(self, api: Ctx) -> None:
        mine = api.post("/api/v1/quant/experiments", json={"spec": _spec(api, grid={}), "run_async": False}).json()
        assert api.get(f"/api/v1/quant/experiments/{mine['id']}", "admin").status_code == 404


class TestMemory:
    def test_notes_bookmarks_and_search(self, api: Ctx) -> None:
        note = api.post(
            "/api/v1/memory/items",
            json={
                "title": "Weekend liquidity",
                "body": "Saturday volumes are thin; spreads widen",
                "tags": ["liquidity"],
            },
        ).json()
        api.client.patch(f"/api/v1/memory/items/{note['id']}", json={"bookmarked": True}, headers=api.h())
        marked = api.get("/api/v1/memory/items", params={"bookmarked": True}).json()["items"]
        assert any(m["id"] == note["id"] for m in marked)
        hits = api.get("/api/v1/memory/search", params={"q": "weekend liquidity"}).json()["items"]
        assert hits[0]["id"] == note["id"]

    def test_hypothesis_lifecycle(self, api: Ctx) -> None:
        h = api.post(
            "/api/v1/memory/hypotheses",
            json={
                "title": "Funding spikes precede reversals",
                "statement": "When 8h funding > 0.05 %, 24h returns are negative on average",
            },
        ).json()
        assert h["status"] == "proposed" and len(h["versions"]) == 1
        bad = api.post(f"/api/v1/memory/hypotheses/{h['id']}/versions", json={"status": "supported"})
        assert bad.status_code == 422  # must go through testing, with evidence
        t = api.post(f"/api/v1/memory/hypotheses/{h['id']}/versions", json={"status": "testing"}).json()
        assert t["status"] == "testing"
        no_ev = api.post(f"/api/v1/memory/hypotheses/{h['id']}/versions", json={"status": "rejected"})
        assert no_ev.status_code == 422
        done = api.post(
            f"/api/v1/memory/hypotheses/{h['id']}/versions",
            json={"status": "rejected", "evidence": [{"type": "experiment", "id": "exp_x", "note": "DSR 0.31"}]},
        ).json()
        assert done["status"] == "rejected" and [v["version"] for v in done["versions"]] == [1, 2, 3]
        assert done["versions"][0]["status"] == "proposed"  # history is immutable
