"""Fixtures: a fake coord root with two projects, a fake Herdr socket, a fake `coord` and `coord-coordinator`,
and a fixture transcript. Nothing real is touched: no Herdr, no coord state, no Claude transcripts."""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

from fakes import SESSION, FakeHerdr, jl, make_world, transcript_rows  # noqa: E402, F401

from coord_web.app import App, Config  # noqa: E402
from coord_web.server import build  # noqa: E402

PORT = int(os.environ.get("COORD_PORT_BASE") or 24300) + 1


@pytest.fixture
def herdr():
    fake = FakeHerdr()
    yield fake
    fake.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A coord root with projects alpha (writes ai-pro; coordinator + workers) and beta (writes other)."""
    monkeypatch.delenv("HERDR_WORKSPACE_ID", raising=False)
    return make_world(tmp_path, monkeypatch.setenv)


@pytest.fixture
def app(world, herdr) -> App:
    cfg = Config(
        root=world.root,
        socket=herdr.address,
        claude_projects=world.claude,
        coord_bin=str(world.bindir / "coord"),
        coordinator_bin=str(world.bindir / "coord-coordinator"),
        port=PORT,
    )
    return App(cfg)


class Client:
    def __init__(self, port: int, cookie: str | None = None) -> None:
        self.port, self.cookie = port, cookie

    def req(self, method, path, body=None, headers=None, raw_body=None, timeout=5):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if self.cookie:
            h["Cookie"] = self.cookie
        if method == "POST":
            h.update(
                {"Content-Type": "application/json", "X-Coord-Web": "1", "Origin": f"http://127.0.0.1:{self.port}"}
            )
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        data = raw_body if raw_body is not None else (json.dumps(body) if body is not None else None)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.read()
        c.close()
        try:
            parsed = json.loads(out) if out else None
        except ValueError:
            parsed = out.decode(errors="replace")
        return r, parsed

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.req("POST", path, body if body is not None else {}, **kw)


@pytest.fixture
def server(world, herdr):
    cfg = Config(
        root=world.root,
        socket=herdr.address,
        claude_projects=world.claude,
        coord_bin=str(world.bindir / "coord"),
        coordinator_bin=str(world.bindir / "coord-coordinator"),
        port=PORT,
        herdr_bin=str(world.bindir / "herdr"),
    )
    srv, app_, auth = build(cfg)
    t = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
    t.start()

    class S:
        pass

    s = S()
    s.srv, s.app, s.auth, s.port = srv, app_, auth, cfg.port
    s.anon = Client(cfg.port)
    r, _ = s.anon.get(f"/login?token={auth.login_token}")
    assert r.status == 303, r.status
    cookie = r.getheader("Set-Cookie")
    s.set_cookie = cookie
    s.client = Client(cfg.port, cookie.split(";")[0])
    yield s
    srv.shutdown()
    srv.server_close()
