"""API tests for Market Twin (02), Time Machine (03) and Butterfly Engine (04)."""

from __future__ import annotations

from typing import ClassVar

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from nexus.core.timeutil import to_ms
from nexus.events.seed import seed_events

from .conftest import END, START, Ctx


class TestTwin:
    def test_network_with_timeline(self, api: Ctx) -> None:
        ids = [api.series["SYN-BTC"], api.series["SYN-ETH"], api.series["SYN-SOL"]]
        res = api.post(
            "/api/v1/twin/network", json={"series_ids": ids, "window": 24 * 30, "step": 24 * 15, "threshold": 0.3}
        ).json()
        assert res["status"] == "estimated"
        cur = res["value"]["current"]
        assert len(cur["nodes"]) == 3 and sum(e["mst"] for e in cur["edges"]) == 2
        assert {"x", "y", "z", "cluster", "centrality"} <= set(cur["nodes"][0])
        assert res["value"]["timeline_meta"]["frames"] == len(res["value"]["timeline"]) >= 5


class TestTimeMachine:
    def _session(self, api: Ctx) -> dict:
        seed_events(api.services)
        body = {
            "name": "H1 2022 replay",
            "series_ids": [api.series["SYN-BTC"], api.series["SYN-ETH"]],
            "start": "2022-02-01",
            "end": "2022-03-31T23:00:00Z",
            "lookback": 200,
        }
        r = api.post("/api/v1/timemachine/sessions", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def test_frame_respects_cursor(self, api: Ctx) -> None:
        sess = self._session(api)
        cursor = "2022-03-01T12:00:00Z"
        fr = api.get(f"/api/v1/timemachine/sessions/{sess['id']}/frame", params={"cursor": cursor}).json()
        c = to_ms(cursor)
        for s in fr["series"]:
            assert max(b[0] for b in s["bars"]) == c
            assert s["indicators"]["ewma_vol"] > 0
        for e in fr["events"]:
            assert e["known_at"] <= c
            assert e["occurs_at"] <= c or (e["upcoming"] and e["scheduled"])
        assert any(e["slug"] == "fomc-2022-03-16" and e["upcoming"] for e in fr["events"])  # scheduled, announced
        assert not any(e["slug"] == "terra-ust-depeg" for e in fr["events"])  # unscheduled, in the future

    def test_ephemeral_frame_matches_session_frame_and_needs_only_read(self, api: Ctx) -> None:
        sess = self._session(api)
        cursor = "2022-03-01T12:00:00Z"
        saved = api.get(f"/api/v1/timemachine/sessions/{sess['id']}/frame", params={"cursor": cursor}).json()
        params = {"series_ids": sess["series_ids"], "start": str(sess["start"]), "end": str(sess["end"])}
        params |= {"cursor": cursor, "lookback": sess["lookback"]}
        r = api.get("/api/v1/timemachine/frame", who="viewer", params=params)
        assert r.status_code == 200, r.text
        eph = r.json()
        assert eph["session_id"] is None
        assert eph["series"] == saved["series"]
        assert [e["slug"] for e in eph["events"]] == [e["slug"] for e in saved["events"]]
        bad = api.get("/api/v1/timemachine/frame", who="viewer", params={**params, "cursor": "2030-01-01"})
        assert bad.status_code == 422

    @settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(offset_h=st.integers(min_value=0, max_value=58 * 24))
    def test_property_no_bar_after_cursor(self, api: Ctx, offset_h: int) -> None:
        if not hasattr(self, "_sid"):
            TestTimeMachine._sid = self._session(api)["id"]  # type: ignore[attr-defined]
        cursor = to_ms("2022-02-01") + offset_h * 3_600_000
        fr = api.get(f"/api/v1/timemachine/sessions/{self._sid}/frame", params={"cursor": str(cursor)}).json()
        assert all(b[0] <= cursor for s in fr["series"] for b in s["bars"])

    def test_websocket_controls(self, api: Ctx) -> None:
        sess = self._session(api)
        key = api.keys["researcher"]
        with api.client.websocket_connect(f"/api/v1/timemachine/sessions/{sess['id']}/ws?api_key={key}") as ws:
            first = ws.receive_json()
            assert first["type"] == "frame" and first["cursor"] == sess["start"]
            ws.send_json({"action": "step", "bars": 5})
            stepped = ws.receive_json()
            assert stepped["cursor"] == sess["start"] + 5 * 3_600_000
            ws.send_json({"action": "seek", "cursor": "2022-03-10T00:00:00Z"})
            assert ws.receive_json()["cursor"] == to_ms("2022-03-10")
            ws.send_json({"action": "speed", "speed": 100})
            assert ws.receive_json()["speed"] == 100
            ws.send_json({"action": "play"})
            played = ws.receive_json()
            assert played["playing"] is True
            nxt = ws.receive_json()
            assert nxt["cursor"] == played["cursor"] + 3_600_000
            ws.send_json({"action": "pause"})

    def test_websocket_rejects_anonymous(self, api: Ctx) -> None:
        sess = self._session(api)
        with api.client.websocket_connect(f"/api/v1/timemachine/sessions/{sess['id']}/ws") as ws:
            assert ws.receive_json()["type"] == "error"

    def test_compare_periods(self, api: Ctx) -> None:
        body = {
            "series_id": api.series["SYN-BTC"],
            "periods": [
                {"start": "2022-01-01", "end": "2022-01-31T23:00:00Z", "label": "Jan"},
                {"start": "2022-04-01", "end": "2022-04-30T23:00:00Z", "label": "Apr"},
            ],
        }
        res = api.post("/api/v1/timemachine/compare", json=body).json()
        p = res["value"]["periods"]
        assert [x["label"] for x in p] == ["Jan", "Apr"] and p[0]["normalised_path"][0] == 1.0

    def test_notes(self, api: Ctx) -> None:
        sess = self._session(api)
        out = api.post(
            f"/api/v1/timemachine/sessions/{sess['id']}/notes",
            json={"cursor": "2022-02-10T00:00:00Z", "text": "volatility rising"},
        ).json()
        assert out["notes"][-1]["text"] == "volatility rising"


class TestButterfly:
    BASE: ClassVar[dict[str, str]] = {"baseline_start": "2022-01-01", "baseline_end": "2022-06-30T23:00:00Z"}

    def test_scenario_is_simulated_and_reproducible(self, api: Ctx) -> None:
        spec = {
            "series_id": api.series["SYN-BTC"],
            **self.BASE,
            "model": "bootstrap",
            "horizon": 240,
            "n_paths": 500,
            "seed": 11,
            "shocks": [{"at_step": 10, "log_return": -0.15}],
        }
        a = api.post("/api/v1/butterfly/scenario", json=spec).json()
        b = api.post("/api/v1/butterfly/scenario", json=spec).json()
        assert a["status"] == "simulated" and a["provenance"]["seed"] == 11
        assert a["value"] == b["value"]
        assert "SIMULATED SCENARIO" in a["value"]["disclaimer"]
        assert a["value"]["fan"]["p50"][-1] > 0
        assert any(lp["mc_se"] >= 0 for lp in a["value"]["loss_probabilities"])

    def test_gbm_analytic_check(self, api: Ctx) -> None:
        spec = {"series_id": api.series["SYN-ETH"], **self.BASE, "model": "gbm", "horizon": 100, "n_paths": 4000}
        chk = api.post("/api/v1/butterfly/scenario", json=spec).json()["value"]["analytic_check"]
        assert abs(chk["simulated_log_sd"] - chk["log_sd"]) / chk["log_sd"] < 0.05

    def test_sensitivity_and_compare(self, api: Ctx) -> None:
        base = {"series_id": api.series["SYN-BTC"], **self.BASE, "model": "gbm", "horizon": 100, "n_paths": 400}
        tor = api.post("/api/v1/butterfly/sensitivity", json={"base": base, "metric": "median_max_drawdown"}).json()
        assert len(tor["value"]["bars"]) == 3
        assert tor["value"]["bars"][0]["swing"] >= tor["value"]["bars"][-1]["swing"]
        cmp_ = api.post(
            "/api/v1/butterfly/compare",
            json={"scenarios": [{**base, "name": "calm"}, {**base, "name": "stressed", "vol_multiplier": 2.0}]},
        ).json()
        rows = {r["name"]: r for r in cmp_["value"]["scenarios"]}
        assert rows["stressed"]["var_95"] > rows["calm"]["var_95"]

    def test_saved_simulation_report(self, api: Ctx) -> None:
        spec = {
            "name": "Stress −20 %",
            "series_id": api.series["SYN-BTC"],
            **self.BASE,
            "model": "garch_fhs",
            "horizon": 120,
            "n_paths": 300,
            "shocks": [{"at_step": 0, "log_return": -0.2}],
        }
        exp = api.post("/api/v1/butterfly/simulations", json=spec).json()
        assert exp["kind"] == "butterfly.scenario" and exp["result_hash"]
        md = api.get(f"/api/v1/butterfly/simulations/{exp['id']}/report.md").text
        assert md.startswith("# Scenario report") and "SIMULATED SCENARIO" in md and "SHA-256" in md

    def test_limits(self, api: Ctx) -> None:
        spec = {"series_id": api.series["SYN-BTC"], **self.BASE, "horizon": 20_000, "n_paths": 50_000}
        assert api.post("/api/v1/butterfly/scenario", json=spec).status_code == 422


def test_time_range_constants() -> None:
    assert END > START
