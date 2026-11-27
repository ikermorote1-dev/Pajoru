"""API contract, auth, permissions, rate limiting and Market DNA endpoints."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from nexus.api.app import create_app
from nexus.services import Services

from ..conftest import make_settings
from .conftest import PASSWORD, Ctx


class TestMeta:
    def test_health_and_version(self, api: Ctx) -> None:
        assert api.client.get("/api/v1/health").json()["database"] is True
        v = api.client.get("/api/v1/version").json()
        assert {"nexus", "numpy", "scipy", "python"} <= set(v)

    def test_methods_registry_exposes_limitations(self, api: Ctx) -> None:
        body = api.client.get("/api/v1/methods").json()
        ids = {m["id"] for m in body["methods"]}
        assert {"dna.garch11", "dna.hmm_regimes", "dna.anomalies"} <= ids
        assert all(m["limitations"] or m["summary"] for m in body["methods"])
        assert set(body["statuses"]) == {
            "observed",
            "calculated",
            "estimated",
            "hypothesis",
            "simulated",
            "unknown",
        }

    def test_error_envelope_and_request_id(self, api: Ctx) -> None:
        r = api.get("/api/v1/series/99999")
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"
        assert r.headers["X-Request-ID"] == r.json()["error"]["request_id"]

    def test_metrics_endpoint(self, api: Ctx) -> None:
        api.client.get("/api/v1/health")
        assert "nexus_http_requests_total" in api.client.get("/api/v1/metrics").text

    def test_openapi_lists_core_routes(self, api: Ctx) -> None:
        paths = api.client.get("/api/v1/openapi.json").json()["paths"]
        for p in (
            "/api/v1/series",
            "/api/v1/dna/{series_id}/regimes",
            "/api/v1/auth/keys",
            "/api/v1/jobs/{job_id}",
        ):
            assert p in paths


class TestAuth:
    def test_anonymous_is_rejected_without_public_read(self, api: Ctx) -> None:
        r = api.client.get("/api/v1/series")
        assert r.status_code == 401 and r.json()["error"]["code"] == "authentication_required"

    def test_invalid_key(self, api: Ctx) -> None:
        r = api.client.get("/api/v1/series", headers={"Authorization": "Bearer nxk_nope_nope_nope"})
        assert r.status_code == 401

    def test_viewer_cannot_research(self, api: Ctx) -> None:
        body = {"provider": "synthetic", "symbol": "SYN-BTC", "start": "2022-01-01", "end": "2022-01-02"}
        assert api.post("/api/v1/data/ingest", "viewer", json=body).status_code == 403
        assert api.post("/api/v1/data/ingest", "researcher", json=body).status_code == 202

    def test_cookie_session_requires_csrf_for_unsafe_methods(self, api: Ctx) -> None:
        c = TestClient(api.client.app)
        r = c.post("/api/v1/auth/login", json={"email": "researcher@test.local", "password": PASSWORD})
        assert r.status_code == 200
        csrf = r.json()["csrf_token"]
        assert c.get("/api/v1/auth/me").json()["kind"] == "user"
        body = {"name": "k1", "scopes": ["read"]}
        assert c.post("/api/v1/auth/keys", json=body).status_code == 403  # no CSRF header
        r = c.post("/api/v1/auth/keys", json=body, headers={"X-CSRF-Token": csrf})
        assert r.status_code == 200 and r.json()["key"].startswith("nxk_")
        # new key works, then revoke it
        key = r.json()["key"]
        assert c.get("/api/v1/series", headers={"Authorization": f"Bearer {key}"}).status_code == 200
        assert c.delete(f"/api/v1/auth/keys/{r.json()['id']}", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert api.client.get("/api/v1/series", headers={"Authorization": f"Bearer {key}"}).status_code == 401
        assert c.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200

    def test_wrong_password(self, api: Ctx) -> None:
        r = api.client.post("/api/v1/auth/login", json={"email": "researcher@test.local", "password": "nope nope nope"})
        assert r.status_code == 401

    def test_key_scopes_cannot_exceed_role(self, api: Ctx) -> None:
        c = TestClient(api.client.app)
        csrf = c.post("/api/v1/auth/login", json={"email": "viewer@test.local", "password": PASSWORD}).json()[
            "csrf_token"
        ]
        r = c.post("/api/v1/auth/keys", json={"name": "x", "scopes": ["admin"]}, headers={"X-CSRF-Token": csrf})
        assert r.status_code == 403  # viewer lacks the research scope needed to manage keys

    def test_registration(self, api: Ctx) -> None:
        assert api.client.get("/api/v1/auth/me").json()["registration_open"] is True
        r = api.client.post("/api/v1/auth/register", json={"email": "new@test.local", "password": "long enough pw"})
        assert r.status_code == 200 and r.json()["role"] == "researcher"
        assert (
            api.client.post(
                "/api/v1/auth/register", json={"email": "new@test.local", "password": "long enough pw"}
            ).status_code
            == 409
        )


class TestRateLimit:
    def test_429_with_retry_after(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        settings = make_settings(tmp_path, public_read=True, rate_limit_capacity=3, rate_limit_refill_per_s=0.01)
        services = Services.create(settings)
        with TestClient(create_app(settings, services)) as c:
            codes = [c.get("/api/v1/series").status_code for _ in range(5)]
            assert codes[:3] == [200, 200, 200] and codes[3] == 429
            r = c.get("/api/v1/series")
            assert int(r.headers["Retry-After"]) >= 1
            assert r.json()["error"]["code"] == "rate_limited"
        services.close()

    def test_heavy_anonymous_posts_cost_ten_tokens(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        settings = make_settings(tmp_path, public_read=True, rate_limit_capacity=15, rate_limit_refill_per_s=0.01)
        services = Services.create(settings)
        body = {"profile_id": "mfp-signature-reported", "account_size": 50_000, "model": {"win_rate": 0.45}}
        with TestClient(create_app(settings, services)) as c:
            first = c.post("/api/v1/risk/prop-challenge", json=body)
            assert first.status_code == 200 and int(first.headers["X-RateLimit-Remaining"]) == 5
            assert c.post("/api/v1/risk/prop-challenge", json=body).status_code == 429
            assert c.get("/api/v1/series").status_code == 200  # light requests still fit in the bucket
        services.close()

    def test_public_read_allows_anonymous_get_only(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        settings = make_settings(tmp_path, public_read=True)
        services = Services.create(settings)
        with TestClient(create_app(settings, services)) as c:
            assert c.get("/api/v1/series").status_code == 200
            body = {"provider": "synthetic", "symbol": "SYN-BTC", "start": "2022-01-01", "end": "2022-01-02"}
            assert c.post("/api/v1/data/ingest", json=body).status_code == 401
        services.close()


class TestData:
    def test_series_metadata_has_provenance_fields(self, api: Ctx) -> None:
        items = api.get("/api/v1/series").json()["items"]
        btc = next(i for i in items if i["symbol"] == "SYN-BTC" and i["kind"] == "ohlcv")
        for field in (
            "provider",
            "timezone",
            "resolution",
            "license",
            "update_frequency",
            "synthetic",
            "rows",
            "missing_rows",
            "quality_score",
            "first",
            "last",
        ):
            assert field in btc
        assert btc["synthetic"] is True  # acceptance B-5 (API side)

    def test_bars_downsampling(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        full = api.get(f"/api/v1/series/{sid}/bars").json()
        assert full["status"] == "observed" and len(full["rows"]) == 181 * 24
        small = api.get(f"/api/v1/series/{sid}/bars", params={"max_points": 500}).json()
        assert small["downsampled"] and len(small["rows"]) <= 500
        assert small["resolution"] == "12h" and small["aggregation"] == "ohlcv_resample"
        # Aggregation keeps the true range: extremes, first open, last close and total volume are preserved.
        f, d = np.array(full["rows"]), np.array(small["rows"])
        assert d[:, 2].max() == f[:, 2].max() and d[:, 3].min() == f[:, 3].min()
        assert d[0, 1] == f[0, 1] and d[-1, 4] == f[-1, 4]
        assert d[:, 5].sum() == pytest.approx(f[:, 5].sum())
        assert (d[:, 0] % (12 * 3_600_000) == 0).all()
        same = api.get(f"/api/v1/series/{sid}/bars", params={"max_points": 10_000}).json()
        assert not same["downsampled"] and same["resolution"] == "1h" and same["aggregation"] is None

    def test_ingest_job_roundtrip(self, api: Ctx) -> None:
        body = {
            "provider": "synthetic",
            "symbol": "SYN-AVAX",
            "start": "2022-01-01",
            "end": "2022-01-31T23:00:00Z",
        }
        ref = api.post("/api/v1/data/ingest", json=body).json()
        api.drain()
        job = api.get(ref["poll"]).json()
        assert job["status"] == "succeeded" and job["result"]["rows_written"] == 31 * 24

    def test_csv_upload(self, api: Ctx) -> None:
        csv = "time,open,high,low,close,volume\n" + "\n".join(
            f"2024-01-01T{h:02d}:00:00Z,{100 + h},{101 + h},{99 + h},{100.5 + h},10" for h in range(24)
        )
        r = api.post(
            "/api/v1/data/upload",
            files={"file": ("x.csv", csv, "text/csv")},
            data={"symbol": "MYDATA", "resolution": "1h"},
        )
        assert r.status_code == 200 and r.json()["rows_written"] == 24
        assert r.json()["series"]["provider"] == "upload"


class TestDNA:
    def test_volatility_envelope(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        body = api.get(f"/api/v1/dna/{sid}/volatility", params={"window": 168}).json()
        assert body["status"] == "calculated"
        assert body["provenance"]["method_id"] == "dna.volatility_estimators"
        assert len(body["provenance"]["data_snapshots"][0]) == 64
        assert any("SYNTHETIC" in w for w in body["warnings"])
        ann = body["value"]["annualised"]
        assert 0.1 < ann["close_to_close"] < 3.0
        assert body["uncertainty"]["kind"] == "se"

    def test_regimes_against_ground_truth(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        body = api.get(f"/api/v1/dna/{sid}/regimes", params={"states": 2}).json()
        assert body["status"] == "estimated"
        assert any("non-causal" in lim for lim in body["provenance"]["limitations"])
        assert body["value"]["ground_truth_check"]["accuracy"] > 0.6
        assert body["value"]["segments"]

    def test_anomalies_ground_truth_scores(self, api: Ctx) -> None:
        sid = api.series["SYN-ETH"]
        body = api.get(f"/api/v1/dna/{sid}/anomalies").json()
        gt = body["value"]["ground_truth_check"]
        assert gt["return_shocks"]["recall"] >= 0.5
        assert set(body["value"]["counts"]) == {"return_shocks", "volume_spikes", "variance_breaks"}

    def test_correlation_and_lead_lag(self, api: Ctx) -> None:
        ids = [api.series["SYN-BTC"], api.series["SYN-ETH"], api.series["SYN-SOL"]]
        body = api.post("/api/v1/dna/correlation", json={"series_ids": ids}).json()
        m = body["value"]["matrix"]
        assert len(m) == 3 and m[0][0] == 1.0 and 0.3 < m[0][1] < 0.99
        assert len(body["provenance"]["data_snapshots"]) == 3
        ll = api.get("/api/v1/dna/lead-lag", params={"a": ids[0], "b": ids[1], "max_lag": 6}).json()
        assert ll["value"]["best_lag"] == 0

    def test_seasonality_detects_generator_pattern(self, api: Ctx) -> None:
        body = api.get(f"/api/v1/dna/{api.series['SYN-BTC']}/seasonality").json()
        assert body["value"]["kruskal_p"] < 0.01
        assert body["value"]["peak_hour"] in range(12, 19)

    def test_garch_and_fingerprint_and_analogs(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        g = api.get(f"/api/v1/dna/{sid}/garch").json()
        assert g["status"] == "estimated" and 0.5 < g["value"]["persistence"] < 1.0
        f = api.get(f"/api/v1/dna/{sid}/fingerprint").json()
        assert "hurst" in f["value"]["features"]
        a = api.get(f"/api/v1/dna/{sid}/analogs", params={"window": 14, "k": 3, "resolution": "1d"}).json()
        assert a["status"] == "observed" and len(a["value"]["analogs"]) == 3

    def test_insufficient_data_is_explicit(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        r = api.get(f"/api/v1/dna/{sid}/garch", params={"start": "2022-01-01", "end": "2022-01-02"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "insufficient_data"

    def test_mixing_synthetic_and_real_is_rejected(self, api: Ctx) -> None:
        from nexus.db.models import Series

        with api.services.db.session() as s:
            row = s.get(Series, api.series["SYN-SOL"])
            assert row is not None
            row.synthetic = False
        try:
            ids = [api.series["SYN-BTC"], api.series["SYN-SOL"]]
            r = api.post("/api/v1/dna/correlation", json={"series_ids": ids})
            assert r.status_code == 422
        finally:
            with api.services.db.session() as s:
                row = s.get(Series, api.series["SYN-SOL"])
                assert row is not None
                row.synthetic = True


class TestTelemetry:
    def test_usage_and_audit_are_recorded(self, api: Ctx) -> None:
        from sqlalchemy import func, select

        from nexus.db.models import ApiUsage, AuditLog

        api.get("/api/v1/series")
        api.post(
            "/api/v1/data/ingest",
            json={"provider": "synthetic", "symbol": "SYN-BTC", "start": "2022-01-01", "end": "2022-01-02"},
        )
        api.client.app.state.telemetry.flush()  # type: ignore[attr-defined]
        with api.services.db.session() as s:
            assert s.scalar(select(func.count()).select_from(ApiUsage)) > 0
            audit = s.scalars(select(AuditLog).where(AuditLog.method == "POST")).all()
            assert any(a.action.startswith("POST /api/v1/data/ingest") and a.principal_id for a in audit)
            assert all(a.ip_hash is None or len(a.ip_hash) == 64 for a in audit)
