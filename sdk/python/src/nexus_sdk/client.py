"""HTTP client for the NEXUS Ω API (REST + optional WebSocket replay)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx


class NexusError(Exception):
    """Error envelope returned by the API: ``{"error": {code, message, details, request_id}}``."""

    def __init__(
        self, status: int, code: str, message: str, details: dict[str, Any] | None = None, request_id: str | None = None
    ) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message
        self.details = details or {}
        self.request_id = request_id


@dataclass
class Result:
    """An epistemic result: a value with its status and provenance."""

    status: str
    value: Any
    provenance: dict[str, Any]
    uncertainty: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Result:
        return cls(
            status=data["status"],
            value=data["value"],
            provenance=data.get("provenance", {}),
            uncertainty=data.get("uncertainty"),
            warnings=data.get("warnings", []),
        )

    @property
    def snapshots(self) -> list[str]:
        return list(self.provenance.get("data_snapshots", []))

    @property
    def is_simulated(self) -> bool:
        return self.status == "simulated"


@dataclass
class Job:
    id: str
    status: str
    progress: float = 0.0
    result: dict[str, Any] | None = None
    error: str | None = None

    @property
    def done(self) -> bool:
        return self.status in ("succeeded", "failed", "cancelled")


class NexusClient:
    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str | None = None,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        headers = {"User-Agent": "nexus-omega-sdk/0.1"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(
            base_url=self.base_url + "/api/v1", headers=headers, timeout=timeout, transport=transport
        )

    # ------------------------------------------------------------------ plumbing
    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._http.request(method, path, **kwargs)
        if resp.status_code >= 400:
            try:
                err = resp.json()["error"]
            except (ValueError, KeyError):
                err = {"code": "http_error", "message": resp.text[:300]}
            raise NexusError(
                resp.status_code,
                err.get("code", "error"),
                err.get("message", ""),
                err.get("details"),
                err.get("request_id"),
            )
        ctype = resp.headers.get("content-type", "")
        return resp.json() if ctype.startswith("application/json") else resp.text

    def _get(self, path: str, **params: Any) -> Any:
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def _post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self._request("POST", path, json=body or {})

    def _result(self, data: dict[str, Any]) -> Result:
        return Result.from_json(data)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> NexusClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ meta & jobs
    def health(self) -> dict[str, Any]:
        return self._get("/health")

    def methods(self) -> list[dict[str, Any]]:
        return self._get("/methods")["methods"]

    def job(self, job_id: str) -> Job:
        d = self._get(f"/jobs/{job_id}")
        return Job(id=d["id"], status=d["status"], progress=d["progress"], result=d.get("result"), error=d.get("error"))

    def wait(self, job_id: str, *, timeout: float = 900.0, poll: float = 0.5) -> Job:
        deadline = time.monotonic() + timeout
        while True:
            j = self.job(job_id)
            if j.done:
                if j.status != "succeeded":
                    raise NexusError(500, "job_failed", j.error or j.status, {"job_id": job_id})
                return j
            if time.monotonic() > deadline:
                raise TimeoutError(f"job {job_id} did not finish within {timeout}s")
            time.sleep(poll)

    # ------------------------------------------------------------------ data
    def series(self, *, kind: str | None = None, synthetic: bool | None = None) -> list[dict[str, Any]]:
        return self._get("/series", kind=kind, synthetic=synthetic)["items"]

    def find_series(self, symbol: str, *, resolution: str | None = None, kind: str = "ohlcv") -> dict[str, Any]:
        for s in self.series(kind=kind):
            if s["symbol"] == symbol and (resolution is None or s["resolution"] == resolution):
                return s
        raise NexusError(404, "not_found", f"series {symbol} not found")

    def bars(
        self, series_id: int, *, start: str | None = None, end: str | None = None, max_points: int | None = None
    ) -> list[list[float]]:
        return self._get(f"/series/{series_id}/bars", start=start, end=end, max_points=max_points)["rows"]

    def bars_frame(self, series_id: int, **kwargs: Any) -> Any:
        import pandas as pd

        rows = self.bars(series_id, **kwargs)
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
        return df

    def ingest(
        self,
        provider: str,
        symbol: str,
        start: str,
        end: str,
        *,
        resolution: str = "1h",
        kind: str = "ohlcv",
        wait: bool = True,
    ) -> Job:
        ref = self._post(
            "/data/ingest",
            {
                "provider": provider,
                "symbol": symbol,
                "resolution": resolution,
                "start": start,
                "end": end,
                "kind": kind,
            },
        )
        return self.wait(ref["job_id"]) if wait else self.job(ref["job_id"])

    # ------------------------------------------------------------------ System 01 — Market DNA
    def volatility(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/volatility", **params))

    def garch(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/garch", **params))

    def regimes(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/regimes", **params))

    def anomalies(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/anomalies", **params))

    def seasonality(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/seasonality", **params))

    def fingerprint(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/fingerprint", **params))

    def analogs(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/dna/{series_id}/analogs", **params))

    def correlation(self, series_ids: list[int], **params: Any) -> Result:
        return self._result(self._post("/dna/correlation", {"series_ids": series_ids, **params}))

    def lead_lag(self, a: int, b: int, **params: Any) -> Result:
        return self._result(self._get("/dna/lead-lag", a=a, b=b, **params))

    # ------------------------------------------------------------------ System 02/03/04
    def network(self, series_ids: list[int], **params: Any) -> Result:
        return self._result(self._post("/twin/network", {"series_ids": series_ids, **params}))

    def replay_session(self, series_ids: list[int], start: str, end: str, **params: Any) -> dict[str, Any]:
        return self._post("/timemachine/sessions", {"series_ids": series_ids, "start": start, "end": end, **params})

    def frame(self, session_id: str, cursor: str | int) -> dict[str, Any]:
        return self._get(f"/timemachine/sessions/{session_id}/frame", cursor=str(cursor))

    def replay_stream(self, session_id: str, *, speed: float = 10.0, steps: int = 10) -> Iterator[dict[str, Any]]:
        """Server-driven playback over WebSocket (requires ``nexus-omega-sdk[websocket]``)."""
        from websockets.sync.client import connect

        ws_url = self.base_url.replace("http", "ws", 1) + f"/api/v1/timemachine/sessions/{session_id}/ws"
        if self.api_key:
            ws_url += f"?api_key={self.api_key}"
        with connect(ws_url) as ws:
            first = json.loads(ws.recv())
            if first.get("type") == "error":
                raise NexusError(401, first.get("code", "error"), first.get("message", ""))
            yield first
            ws.send(json.dumps({"action": "speed", "speed": speed}))
            json.loads(ws.recv())
            ws.send(json.dumps({"action": "play"}))
            for _ in range(steps):
                msg = json.loads(ws.recv())
                if msg.get("type") == "end":
                    break
                yield msg
            ws.send(json.dumps({"action": "pause"}))

    def compare_periods(self, series_id: int, periods: list[dict[str, str]]) -> Result:
        return self._result(self._post("/timemachine/compare", {"series_id": series_id, "periods": periods}))

    def scenario(self, **spec: Any) -> Result:
        return self._result(self._post("/butterfly/scenario", spec))

    def sensitivity(self, base: dict[str, Any], metric: str = "p_loss_10") -> Result:
        return self._result(self._post("/butterfly/sensitivity", {"base": base, "metric": metric}))

    # ------------------------------------------------------------------ System 05/06/07/08
    def investigate(self, question: str, *, series_ids: list[int] | None = None, wait: bool = True) -> dict[str, Any]:
        ref = self._post("/investigations", {"question": question, "series_ids": series_ids})
        if wait:
            self.wait(ref["poll"].rsplit("/", 1)[-1])
        return self._get(f"/investigations/{ref['id']}")

    def rule_profiles(self) -> list[dict[str, Any]]:
        return self._get("/risk/profiles")["items"]

    def analyze_equity(
        self,
        equity: list[tuple[int | str, float]],
        *,
        profile_id: str | None = None,
        params: dict[str, Any] | None = None,
        account_size: float | None = None,
    ) -> Result:
        return self._result(
            self._post(
                "/risk/analyze-equity",
                {"equity": equity, "profile_id": profile_id, "params": params, "account_size": account_size},
            )
        )

    def prop_challenge(self, **body: Any) -> Result:
        return self._result(self._post("/risk/prop-challenge", body))

    def tail_risk(self, series_id: int, **params: Any) -> Result:
        return self._result(self._get(f"/risk/series/{series_id}/tail", **params))

    def events(self, **filters: Any) -> list[dict[str, Any]]:
        return self._get("/events", **filters)["items"]

    def event_study(self, **body: Any) -> Result:
        return self._result(self._post("/events/study", body))

    def signals(self) -> list[dict[str, Any]]:
        return self._get("/quant/signals")["items"]

    def experiment(self, spec: dict[str, Any], *, parent_id: str | None = None, wait: bool = True) -> dict[str, Any]:
        ref = self._post("/quant/experiments", {"spec": spec, "parent_id": parent_id})
        if wait:
            self.wait(ref["poll"].rsplit("/", 1)[-1])
        return self._get(f"/quant/experiments/{ref['id']}")

    def rerun(self, experiment_id: str) -> dict[str, Any]:
        return self._post(f"/quant/experiments/{experiment_id}/rerun")

    # ------------------------------------------------------------------ System 09/12
    def search(self, q: str, **params: Any) -> list[dict[str, Any]]:
        return self._get("/memory/search", q=q, **params)["items"]

    def publish(self, experiment_id: str, title: str, abstract: str, limitations: str = "") -> dict[str, Any]:
        return self._post(
            "/network/publications",
            {"experiment_id": experiment_id, "title": title, "abstract": abstract, "limitations": limitations},
        )

    def verify(self, publication_id: str, *, wait: bool = True) -> dict[str, Any]:
        ref = self._post(f"/network/publications/{publication_id}/verify")
        if wait:
            self.wait(ref["job_id"])
        return self._get(f"/network/publications/{publication_id}")

    def leaderboard(self) -> list[dict[str, Any]]:
        return self._get("/network/leaderboard")["items"]
