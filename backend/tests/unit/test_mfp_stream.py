"""Account stream client against a local WebSocket server: auth header, snapshot/events, resume, rejection."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from websockets.http11 import Response
from websockets.sync.server import ServerConnection, serve

from nexus.risk.mfp_stream import AccountStream

KEY = "fp_test_stream_key"


def _wait(cond: Callable[[], bool], timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def server() -> Iterator[dict[str, Any]]:
    seen: dict[str, Any] = {"auth": [], "paths": [], "connections": 0}

    def check(conn: ServerConnection, request: Any) -> Response | None:
        seen["auth"].append(request.headers.get("Authorization"))
        seen["paths"].append(request.path)
        if request.headers.get("Authorization") != f"Bearer {KEY}":
            return conn.respond(401, '{"error":{"code":"unauthorized","message":"bad key"}}')
        return None

    def handler(ws: ServerConnection) -> None:
        seen["connections"] += 1
        first = seen["connections"] == 1
        ws.send(json.dumps({"type": "hello", "stream_id": "st_1", "environment": "sandbox", "resumed": not first}))
        if first:
            ws.send(json.dumps({"type": "snapshot", "seq": 1, "time": 1000, "account": {"id": "a"}, "positions": []}))
            ws.send(json.dumps({"type": "snapshot_end", "seq": 2, "time": 1001}))
            ws.send(json.dumps({"type": "heartbeat", "time": 1002}))
            closed = {"symbol": "BTC", "side": "long", "size": 1, "close_reason": "stop_loss"}
            ws.send(json.dumps({"type": "position", "event": "closed", "seq": 3, "time": 1003, "position": closed}))
            ws.send(json.dumps({"type": "reconnect"}))
            time.sleep(0.2)
        else:
            ws.send(json.dumps({"type": "fill", "seq": 4, "time": 1004, "fill": {"symbol": "ETH", "price": 10}}))
            time.sleep(1.0)

    with serve(handler, "127.0.0.1", 0, process_request=check) as srv:
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        seen["url"] = f"ws://127.0.0.1:{srv.socket.getsockname()[1]}/v1/sandbox/stream"
        yield seen
        srv.shutdown()


def test_stream_reads_snapshot_and_events_then_resumes(server: dict[str, Any]) -> None:
    s = AccountStream(KEY, "sandbox", url=server["url"]).start()
    try:
        assert _wait(lambda: s.status()["version"] >= 3)  # snapshot + position + fill after the resume
        st = s.status()
        assert server["auth"][0] == f"Bearer {KEY}" and KEY not in server["paths"][0]
        assert any(e["type"] == "position" and e["reason"] == "stop_loss" for e in st["events"])
        assert (
            "resume=st_1" in server["paths"][1]
            and "last_seq=3" in server["paths"][1]
            and "since=1003" in server["paths"][1]
        )
        assert st["state"] == "live" and st["last_seq"] == 4
    finally:
        s.close()


def test_a_rejected_key_stops_the_client_with_a_reason(server: dict[str, Any]) -> None:
    s = AccountStream("fp_test_wrong", "sandbox", url=server["url"]).start()
    try:
        assert _wait(lambda: s.status()["state"] == "unavailable")
        assert "401" in (s.status()["reason"] or "")
        n = len(server["auth"])
        time.sleep(1.5)
        assert len(server["auth"]) == n  # no retry loop against a wrong key
    finally:
        s.close()


def test_frames_bump_the_version_only_for_state_changes() -> None:
    s = AccountStream(KEY, "sandbox", url="ws://unused")
    s.handle({"type": "heartbeat", "upstream_connected": False})
    assert s.version == 0 and s.status()["upstream_connected"] is False
    s.handle(
        {"type": "order", "event": "canceled", "seq": 9, "time": 5, "order": {"symbol": "SOL", "cancel_reason": "oco"}}
    )
    assert s.version == 1 and s.status()["events"][-1]["reason"] == "oco"
    assert s.handle({"type": "reconnect"}) is False
