"""Auth on every endpoint, the POST guards, the input allowlist and the audit log."""

from __future__ import annotations

import socket

import pytest

GETS = [
    "/",
    "/static/app.js",
    "/static/vendor/xterm-6.0.0.js",
    "/api/overview",
    "/api/repos",
    "/api/panes",
    "/api/project/alpha",
    "/api/project/alpha/chat",
    "/api/project/alpha/stream/web",
    "/api/project/alpha/task/t-run/result",
    "/api/project/alpha/task/t-run/review",
    "/api/project/alpha/task/t-run/diff",
    "/api/dialog?pane=w1:p3",
    "/api/term?pane=w1:p1",
]
POSTS = [
    ("/api/project/alpha/send", {"text": "hi"}),
    ("/api/project/alpha/todo-done", {"n": 1}),
    ("/api/project/alpha/start", {}),
    ("/api/project/alpha/ask", {"writer": "beta", "text": "x"}),
    ("/api/input", {"pane": "w1:p1", "data": "x"}),
    ("/api/answer", {"pane": "w1:p3", "option": 1}),
    ("/api/repos/register", {"name": "x", "path": "/tmp"}),
    ("/api/new-project/plan", {}),
    ("/api/new-project/create", {}),
]


@pytest.mark.parametrize("path", GETS)
def test_every_get_needs_the_session_cookie(server, path):
    r, body = server.anon.get(path)
    assert r.status == 401, path
    r, _ = server.client.get(path, headers={"Cookie": "coord_web=forged"})
    assert r.status == 401, path


@pytest.mark.parametrize("path,body", POSTS)
def test_every_post_needs_the_session_cookie(server, herdr, world, path, body):
    r, _ = server.anon.post(path, body)
    assert r.status == 401, path
    assert herdr.sent() == [] and world.calls() == []


@pytest.mark.parametrize("path", ["/", "/api/overview", "/login?token=x"])
def test_bad_host_is_refused(server, path):
    r, _ = server.client.get(path, headers={"Host": "evil.example:24301"})
    assert r.status == 403


def test_login_is_one_time_and_sets_a_strict_httponly_cookie(server):
    cookie = server.set_cookie
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
    token_value = cookie.split(";")[0].split("=", 1)[1]
    assert token_value != server.auth.login_token  # the cookie holds a session secret, not the login token
    r, _ = server.anon.get("/login?token=" + token_value)
    assert r.status == 403  # the old login token is spent
    r, _ = server.anon.get("/login?token=wrong")
    assert r.status == 403
    fresh = server.auth.new_login()
    r, _ = server.anon.get("/login?token=" + fresh)
    assert r.status == 303


def test_page_has_csp_and_no_framing(server):
    r, body = server.client.get("/")
    assert r.status == 200
    csp = r.getheader("Content-Security-Policy")
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert r.getheader("X-Frame-Options") == "DENY"
    assert "cdn" not in body.lower()  # everything is served from here


def test_static_path_traversal_is_refused(server):
    r, _ = server.client.get("/static/../app.py")
    assert r.status == 404
    r, _ = server.client.get("/static/%2e%2e/app.py")
    assert r.status == 404


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Coord-Web": None},
        {"Origin": "http://evil.example"},
        {"Origin": None},
        {"Content-Type": "text/plain"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_post_guards(server, herdr, headers):
    r, _ = server.client.post("/api/input", {"pane": "w1:p1", "data": "x"}, headers=headers)
    assert r.status == 403
    assert herdr.sent() == []


def test_binds_loopback_only(server):
    assert server.srv.server_address[0] == "127.0.0.1"
    lan = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; this only picks the outward interface address
        lan = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    if lan and not lan.startswith("127."):
        with pytest.raises(OSError):
            socket.create_connection((lan, server.port), timeout=1)


# ------------------------------------------------------------------ allowlist
@pytest.mark.parametrize(
    "pane",
    [
        "w9:p1",  # a pane in no registry
        "w1:p5",  # the worker of a validated task whose worker coord closed
        "nope",  # unknown everywhere
        "w1:p1;rm",  # not a pane id
    ],
)
def test_input_refused_outside_the_registry(server, herdr, pane):
    r, body = server.client.post("/api/input", {"pane": pane, "data": "ls\r"})
    assert r.status in (400, 403), body
    r, _ = server.client.post("/api/input", {"pane": pane, "keys": ["enter"]})
    assert r.status in (400, 403)
    r, _ = server.client.post("/api/answer", {"pane": pane, "option": 1})
    assert r.status in (400, 403)
    r, _ = server.client.get(f"/api/dialog?pane={pane}")
    assert r.status in (400, 403)
    r, _ = server.client.get(f"/api/term?pane={pane}")
    assert r.status in (400, 403)
    assert herdr.sent() == []


def test_input_to_coordinator_and_worker_panes(server, herdr):
    r, body = server.client.post("/api/input", {"pane": "w1:p1", "data": "ls -la\r\x1b[A\x03"})
    assert r.status == 200, body
    r, body = server.client.post("/api/input", {"pane": "w1:p2", "keys": ["esc"]})
    assert r.status == 200, body
    assert [(c["method"], {k: v for k, v in c["params"].items() if k != "pane_id"}) for c in herdr.sent()] == [
        ("pane.send_input", {"text": "ls -la"}),
        ("pane.send_input", {"keys": ["enter"]}),
        ("pane.send_input", {"keys": ["up"]}),
        ("pane.send_input", {"keys": ["ctrl+c"]}),
        ("pane.send_keys", {"keys": ["esc"]}),
    ]
    assert [c["params"]["pane_id"] for c in herdr.sent()] == ["w1:p1"] * 4 + ["w1:p2"]


def test_named_keys_are_limited(server, herdr):
    r, body = server.client.post("/api/input", {"pane": "w1:p1", "keys": ["ctrl+d"]})
    assert r.status == 400 and "not allowed" in body["error"]
    assert herdr.sent() == []


# ------------------------------------------------------------------ audit log
def test_audit_log_records_inputs_and_commands_with_short_bodies(server, world):
    long = "x" * 500
    server.client.post("/api/input", {"pane": "w1:p1", "data": long})
    server.client.post("/api/project/alpha/todo-done", {"n": 1})
    server.client.post("/api/answer", {"pane": "w1:p3", "option": 2})
    rows = world.audit()
    kinds = [(r["action"], r.get("kind") or (r.get("argv") or [None, None])[1]) for r in rows]
    assert ("login", None) in kinds
    assert ("input", "terminal") in kinds and ("run", "todo") in kinds and ("input", "dialog") in kinds
    term = next(r for r in rows if r.get("kind") == "terminal")
    assert term["pane"] == "w1:p1" and term["project"] == "alpha" and term["role"] == "coordinator"
    assert len(term["data"]) < 250 and term["data"].startswith("x" * 200) and "300 more chars" in term["data"]
    run = next(r for r in rows if r["action"] == "run")
    assert run["argv"] == ["coord", "todo", "done", "1"] and run["project"] == "alpha" and run["exit"] == 0
    dialog = next(r for r in rows if r.get("kind") == "dialog")
    assert dialog["option"] == 2 and dialog["keys"] == ["down", "enter"]
    for r in rows:  # the session secret and the login token never reach the log
        assert server.auth.login_token not in str(r) or not server.auth.login_token
        assert server.set_cookie.split(";")[0].split("=", 1)[1] not in str(r)


def test_audit_log_dedupes_reads(server, world):
    for _ in range(3):
        server.app._status_cache.clear()
        server.client.get("/api/project/alpha")
    reads = [r for r in world.audit() if r["action"] == "read"]
    assert len(reads) == 1 and reads[0]["argv"][:3] == ["coord", "status", "--json"]
