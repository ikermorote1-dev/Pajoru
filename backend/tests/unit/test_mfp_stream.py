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


def test_close_codes_follow_the_guide() -> None:
    s = AccountStream(KEY, "sandbox", url="wss://example/stream")
    s.stream_id, s.last_seq, s.last_time = "st_1", 7, 1000
    assert "resume=st_1" in s._url()
    assert s._closed_for_good(4008) is False  # too slow: next connection gets a fresh snapshot
    assert s._url() == "wss://example/stream" and s.stream_id is None
    assert s._closed_for_good(1012) is False and s._now is True  # restarting: reconnect at once
    assert s._closed_for_good(4013) is False and "busy" in (s.reason or "")
    assert s._closed_for_good(4001) is True and s.state == "unavailable"


def test_replayed_events_are_applied_once() -> None:
    s = AccountStream(KEY, "sandbox", url="ws://unused")
    fill = {"type": "fill", "seq": 3, "time": 5, "account_id": "a", "fill": {"id": "f1", "symbol": "BTC"}}
    s.handle(fill)
    v = s.version
    s.handle({**fill, "seq": 9, "replay": True})
    assert s.version == v and len([e for e in s.events if e["type"] == "fill"]) == 1
    # two live edits of the same order are both real changes
    edit = {"type": "order", "event": "edited", "seq": 10, "time": 6, "order": {"id": "o1"}}
    s.handle(edit)
    s.handle({**edit, "seq": 11})
    assert s.version == v + 2


def test_one_socket_per_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import mfp_stream

    started: list[AccountStream] = []
    monkeypatch.setattr(mfp_stream.AccountStream, "start", lambda self: started.append(self) or self)
    a = mfp_stream.shared_stream(KEY, "sandbox")
    b = mfp_stream.shared_stream(KEY, "sandbox")
    assert a is b and len(started) == 1
    mfp_stream.release_stream(a)
    assert a.state != "closed"  # still used by the second session
    mfp_stream.release_stream(b)
    assert a.state == "closed"
