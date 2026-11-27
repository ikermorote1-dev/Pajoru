"""API tests for the Control Center (System 11) and the Research Network (System 12)."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from nexus.control.users import create_api_key, create_user
from nexus.core.security import Role
from nexus.db.models import Experiment, Publication
from nexus.network.service import quality_components, quality_score

from .conftest import PASSWORD, Ctx


def _second_researcher(api: Ctx) -> dict[str, str]:
    with api.services.db.session() as s:
        from sqlalchemy import select

        from nexus.db.models import User

        u = s.scalar(select(User).where(User.email == "peer@test.local"))
        if u is None:
            u = create_user(s, "peer@test.local", PASSWORD, role=Role.RESEARCHER)
        _, key = create_api_key(s, u.id, "peer", ["read", "research"])
    return {"Authorization": f"Bearer {key}"}


class TestControl:
    def test_status_and_data_sources(self, api: Ctx) -> None:
        st = api.get("/api/v1/control/status").json()
        assert st["database"]["ok"] and st["database"]["dialect"] in ("sqlite", "postgresql")
        assert "workers" in st and "jobs" in st and st["checks"]["database"] is True
        ds = api.get("/api/v1/control/data-sources").json()["items"]
        assert all(d["freshness"] == "static" for d in ds if d["synthetic"])

    def test_model_health_recorded(self, api: Ctx) -> None:
        api.get(f"/api/v1/dna/{api.series['SYN-ETH']}/garch")
        items = api.get("/api/v1/control/models").json()["items"]
        assert any(i["method_id"] == "dna.garch11" and i["status"] in ("ok", "degraded") for i in items)

    def test_admin_only_sections(self, api: Ctx) -> None:
        for path in (
            "/api/v1/control/jobs",
            "/api/v1/control/audit",
            "/api/v1/control/errors",
            "/api/v1/control/usage",
            "/api/v1/control/users",
        ):
            assert api.get(path).status_code == 403, path
            assert api.get(path, "admin").status_code == 200, path

    def test_user_admin(self, api: Ctx) -> None:
        users = api.get("/api/v1/control/users", "admin").json()["items"]
        viewer = next(u for u in users if u["email"] == "viewer@test.local")
        r = api.client.patch(
            f"/api/v1/control/users/{viewer['id']}", json={"role": "researcher"}, headers=api.h("admin")
        )
        assert r.status_code == 200 and r.json()["role"] == "researcher"
        api.client.patch(f"/api/v1/control/users/{viewer['id']}", json={"role": "viewer"}, headers=api.h("admin"))

    def test_error_capture(self, api: Ctx) -> None:
        api.services.errors.capture(RuntimeError("boom"), context={"path": "/x"})
        errs = api.get("/api/v1/control/errors", "admin").json()["items"]
        fp = next(e["fingerprint"] for e in errs if e["message"] == "boom")
        assert api.post(f"/api/v1/control/errors/{fp}/resolve", "admin").json()["resolved"]


def _experiment(api: Ctx) -> dict[str, Any]:
    spec = {
        "name": "Network test MA",
        "series_id": api.series["SYN-BTC"],
        "signal": "ma_crossover",
        "grid": {"fast": [12, 24], "slow": [96]},
        "bootstrap": 0,
        "validation": {"method": "walk_forward", "train_bars": 1500, "test_bars": 500},
    }
    return api.post("/api/v1/quant/experiments", json={"spec": spec, "run_async": False}).json()


class TestNetwork:
    def test_publish_verify_review_leaderboard(self, api: Ctx) -> None:
        exp = _experiment(api)
        body = {
            "experiment_id": exp["id"],
            "title": "Trend following on synthetic BTC",
            "abstract": "Walk-forward test of a moving-average crossover with costs.",
            "limitations": "Synthetic data; single asset; fixed slippage; no market impact. " * 3,
        }
        pub = api.post("/api/v1/network/publications", json=body).json()
        assert pub["manifest_hash"] and pub["result_hash"] == exp["result_hash"]
        before = pub["quality"]["score"]
        peer = _second_researcher(api)
        v = api.client.post(f"/api/v1/network/publications/{pub['id']}/verify", headers=peer).json()
        api.drain()
        detail = api.get(f"/api/v1/network/publications/{pub['id']}").json()
        assert detail["verifications"][0]["status"] == "reproduced", detail["verifications"]
        assert detail["quality"]["components"]["reproducibility"] == 1.0  # independent reproduction
        assert v["verification_id"]
        r = api.client.post(
            f"/api/v1/network/publications/{pub['id']}/reviews",
            headers=peer,
            json={"checklist": {"no_look_ahead": True, "costs_included": True}, "comment": "ok"},
        )
        assert r.status_code == 200
        assert (
            api.post(
                f"/api/v1/network/publications/{pub['id']}/reviews", json={"checklist": {}, "comment": "self"}
            ).status_code
            == 403
        )
        board = api.get("/api/v1/network/leaderboard").json()
        row = next(x for x in board["items"] if x["id"] == pub["id"])
        assert row["score"] > before
        assert "Trading performance is deliberately excluded" in board["note"]

    def test_data_drift_is_detected(self, api: Ctx) -> None:
        exp = _experiment(api)
        pub = api.post(
            "/api/v1/network/publications",
            json={
                "experiment_id": exp["id"],
                "title": "Drift detection test",
                "abstract": "Check that data revisions are reported as data drift.",
                "limitations": "test",
            },
        ).json()
        from sqlalchemy import select

        from nexus.db.models import Bar

        with api.services.db.session() as s:
            bar = s.scalars(select(Bar).where(Bar.series_id == api.series["SYN-BTC"]).limit(1)).one()
            original = bar.close
            bar.close = original * 1.01
        try:
            api.post(f"/api/v1/network/publications/{pub['id']}/verify")
            api.drain()
            detail = api.get(f"/api/v1/network/publications/{pub['id']}").json()
            assert detail["verifications"][0]["status"] == "data_drift"
        finally:
            with api.services.db.session() as s:
                bar = s.scalars(select(Bar).where(Bar.series_id == api.series["SYN-BTC"]).limit(1)).one()
                bar.close = original

    def test_fork(self, api: Ctx) -> None:
        exp = _experiment(api)
        pub = api.post(
            "/api/v1/network/publications",
            json={
                "experiment_id": exp["id"],
                "title": "Forkable research",
                "abstract": "A publication others can fork and rerun.",
                "limitations": "none listed",
            },
        ).json()
        peer = _second_researcher(api)
        fk = api.client.post(f"/api/v1/network/publications/{pub['id']}/fork", headers=peer).json()
        api.drain()
        out = api.client.get(f"/api/v1/quant/experiments/{fk['id']}", headers=peer).json()
        assert out["status"] == "succeeded" and out["result_hash"] == exp["result_hash"]

    def test_score_ignores_returns(self, api: Ctx) -> None:
        """Acceptance F-3: performance numbers do not enter the quality score."""
        exp = _experiment(api)
        pub = api.post(
            "/api/v1/network/publications",
            json={
                "experiment_id": exp["id"],
                "title": "Score invariance",
                "abstract": "Score must not depend on returns.",
                "limitations": "test",
            },
        ).json()
        with api.services.db.session() as s:
            p = s.get(Publication, pub["id"])
            assert p is not None
            base = quality_score(quality_components(s, p))
            e = s.get(Experiment, exp["id"])
            assert e is not None
            hacked = dict(e.result or {})
            hacked["oos_metrics"] = {**(hacked.get("oos_metrics") or {}), "sharpe": 99.0, "total_return": 1000.0}
            e.result = hacked
            p.manifest = {**p.manifest, "result_summary": {**p.manifest["result_summary"], "summary": "huge returns"}}
            s.flush()
            assert quality_score(quality_components(s, p)) == base


def test_public_read_can_browse_network(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from nexus.api.app import create_app
    from nexus.services import Services

    from ..conftest import make_settings

    settings = make_settings(tmp_path, public_read=True)
    services = Services.create(settings)
    with TestClient(create_app(settings, services)) as c:
        assert c.get("/api/v1/network/leaderboard").status_code == 200
        assert c.post("/api/v1/network/publications", json={}).status_code in (401, 422)
    services.close()
