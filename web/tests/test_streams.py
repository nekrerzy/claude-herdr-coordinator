"""Server-sent event streams: the chat (transcript as it grows) and the terminal (observe, poll fallback)."""

from __future__ import annotations

import base64
import http.client
import json
import time

from conftest import jl


def sse(server, path: str, want: int, timeout: float = 6.0) -> list[tuple[str, dict]]:
    """Read events from an SSE endpoint until `want` events arrived (or timeout)."""
    c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=timeout)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{server.port}", "Cookie": server.client.cookie})
    r = c.getresponse()
    assert r.status == 200, r.read()
    assert r.getheader("Content-Type") == "text/event-stream"
    events, event, deadline = [], None, time.monotonic() + timeout
    while len(events) < want and time.monotonic() < deadline:
        line = r.fp.readline().decode()
        if not line:
            break
        line = line.rstrip("\n")
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            events.append((event, json.loads(line[6:])))
    c.close()
    return events


def test_chat_stream_sends_items_then_new_lines_and_status(server, world):
    import threading

    def append_later():
        time.sleep(0.8)
        with open(world.transcript, "a") as fh:
            fh.write(jl({"type": "user", "uuid": "late", "message": {"content": "a later message"}}))

    threading.Thread(target=append_later, daemon=True).start()
    events = sse(server, "/api/project/alpha/chat", want=4)
    kinds = [e for e, _ in events]
    assert kinds[:3] == ["reset", "items", "status"]
    first = events[1][1]
    assert [i["kind"] for i in first["items"]] == ["user", "assistant", "tool", "result"]
    assert first["info"]["context_pct"] == 18
    assert events[2][1]["status"] == "idle"
    assert events[3] == (
        "items",
        {
            "items": [{"kind": "user", "id": "late", "ts": None, "text": "a later message"}],
            "info": events[3][1]["info"],
        },
    )


def test_chat_stream_for_an_unknown_project_is_404(server):
    r, body = server.client.get("/api/project/nope/chat")
    assert r.status == 404


def test_term_observe_unwraps_base64(server, world):
    fake = world.bindir / "herdr"
    payload = base64.b64encode(b"\x1b[32mgreen").decode()
    fake.write_text(f'#!/bin/sh\necho \'{{"bytes": "{payload}"}}\'\necho "$@" > {world.tmp}/observe-args\n')
    fake.chmod(0o755)
    events = sse(server, "/api/term?pane=w1:p2&mode=observe&cols=100&rows=30", want=4)
    assert events[0] == ("hello", {"pane": "w1:p2", "project": "alpha", "role": "worker", "task": "t-run"})
    assert events[1] == ("mode", {"mode": "observe"})
    assert base64.b64decode(events[2][1]["b64"]) == b"\x1b[32mgreen"
    assert events[3][0] == "end"
    args = (world.tmp / "observe-args").read_text().split()
    assert args == ["terminal", "session", "observe", "w1:p2", "--cols", "100", "--rows", "30"]


def test_term_falls_back_to_poll_when_observe_fails(server, world):
    fake = world.bindir / "herdr"
    fake.write_text("#!/bin/sh\necho 'unknown command' >&2\nexit 2\n")
    fake.chmod(0o755)
    events = sse(server, "/api/term?pane=w1:p1&mode=observe", want=4)
    assert events[1][0] == "mode" and events[2] == (
        "mode",
        {"mode": "poll", "reason": "observe gave no output unknown command"},
    )
    assert events[3] == ("frame", {"text": "\x1b[31mhello\x1b[0m", "status": "idle"})


def test_term_poll_mode(server):
    events = sse(server, "/api/term?pane=w1:p1&mode=poll", want=2)
    assert events[1][0] == "frame" and "hello" in events[1][1]["text"]


def test_term_for_an_unknown_pane_is_refused(server, herdr):
    r, body = server.client.get("/api/term?pane=w9:p1")
    assert r.status == 403 and "registry" in body["error"]


def test_term_poll_ends_when_the_pane_closes(server, herdr):
    import threading

    def close_later():
        time.sleep(0.5)
        herdr.panes.pop("w1:p1")

    threading.Thread(target=close_later, daemon=True).start()
    events = sse(server, "/api/term?pane=w1:p1&mode=poll", want=3)
    assert events[-1][0] == "end" and "pane_not_found" in events[-1][1]["reason"]


def test_closing_an_idle_observe_terminal_stops_the_subprocess(server, world, monkeypatch):
    """A quiet pane sends no bytes; keepalives must reveal the closed socket so observe is terminated."""
    import os

    import coord_web.server as srvmod

    monkeypatch.setattr(srvmod, "OBSERVE_IDLE_S", 0.2)
    payload = base64.b64encode(b"hi").decode()
    pidfile = world.tmp / "observe.pid"
    fake = world.bindir / "herdr"
    fake.write_text(f'#!/bin/sh\necho $$ > {pidfile}\necho \'{{"bytes": "{payload}"}}\'\nexec sleep 60\n')
    fake.chmod(0o755)
    events = sse(server, "/api/term?pane=w1:p2&mode=observe", want=3)  # closes the connection after 3 events
    assert events[2][0] == "bytes"
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(pid, 9)
        raise AssertionError("observe subprocess still running after the browser closed the stream")
