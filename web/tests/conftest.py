"""Fixtures: a fake coord root with two projects, a fake Herdr socket, a fake `coord` and `coord-coordinator`,
and a fixture transcript. Nothing real is touched: no Herdr, no coord state, no Claude transcripts."""

from __future__ import annotations

import http.client
import json
import os
import socketserver
import sys
import threading
import uuid
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

from coord_web.app import App, Config  # noqa: E402
from coord_web.server import build  # noqa: E402

PORT = int(os.environ.get("COORD_PORT_BASE") or 24300) + 1
SESSION = "11111111-2222-3333-4444-555555555555"


class FakeHerdr:
    """A Herdr JSON-lines socket on a Linux abstract address. Records every call; panes are editable per test."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.panes = {
            "w1:p1": {"pane_id": "w1:p1", "agent": "claude", "agent_status": "idle", "revision": 1},
            "w1:p2": {"pane_id": "w1:p2", "agent": "claude", "agent_status": "working", "revision": 1},
            "w1:p3": {"pane_id": "w1:p3", "agent": "claude", "agent_status": "blocked", "revision": 1},
            "w1:p4": {"pane_id": "w1:p4", "agent": "claude", "agent_status": "idle", "revision": 1},
            "w1:p5": {"pane_id": "w1:p5", "agent": "claude", "agent_status": "idle", "revision": 1},
            "w9:p1": {"pane_id": "w9:p1", "agent": None, "agent_status": None, "revision": 1},
        }
        self.screens = {
            "w1:p3": "Bash command\n  uv run pytest -q\n\nDo you want to proceed?\n❯ 1. Yes\n  2. Yes, and don't ask "
            "again\n  3. No, and tell Claude what to do differently (esc)\n",
        }
        self.workspaces = [{"workspace_id": "w1", "label": "alpha"}]
        self.address = "\0coord-web-test-" + uuid.uuid4().hex
        fake = self

        class H(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                req = json.loads(self.rfile.readline())
                fake.calls.append(req)
                m, p = req["method"], req.get("params") or {}
                pane = fake.panes.get(p.get("pane_id"))
                if m.startswith("pane.") and m != "pane.list" and pane is None:
                    err = {"code": "pane_not_found", "message": p.get("pane_id")}
                    self.wfile.write((json.dumps({"id": req["id"], "error": err}) + "\n").encode())
                    return
                res = {
                    "pane.list": {"panes": list(fake.panes.values())},
                    "pane.get": {"pane": pane},
                    "pane.read": {
                        "read": {"text": fake.screens.get(p.get("pane_id"), "\x1b[31mhello\x1b[0m"), "revision": 1}
                    },
                    "workspace.list": {"workspaces": fake.workspaces},
                }.get(m, {"type": "ok"})
                self.wfile.write((json.dumps({"id": req["id"], "result": res}) + "\n").encode())

        self.server = socketserver.ThreadingUnixStreamServer(self.address, H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def sent(self) -> list[dict]:
        """The input calls (send_input / send_keys) in order."""
        return [c for c in self.calls if c["method"] in ("pane.send_input", "pane.send_keys")]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


FAKE_COORD = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
log = Path(os.environ["FAKE_COORD_LOG"])
with log.open("a") as fh:
    fh.write(json.dumps({"argv": args, "env": {k: os.environ.get(k) for k in
        ("COORD_PROJECT", "COORD_ROLE", "COORD_TASK", "COORD_HOME", "COORD_ROOT")}}) + "\n")
root = Path(os.environ["COORD_ROOT"])
if args[:2] == ["status", "--json"]:
    print(json.dumps([
        {"task": "t-run", "stream": "web", "repos": "ai-pro", "worker": "w@w1:p2", "model": "opus-5-5 ✓",
         "effort": "high ✓", "ctx": "120k/1M 12%", "state": "running", "live": "working", "report": "running",
         "next": "wait", "headline": "-"},
        {"task": "t-dialog", "stream": "web", "repos": "ai-pro", "worker": "w@w1:p3", "model": "opus-5-5",
         "effort": "medium", "ctx": "-", "state": "running", "live": "blocked", "report": "-", "next": "answer",
         "headline": "-"},
        {"task": "t-done", "stream": "web", "repos": "ai-pro", "worker": "w@w1:p5", "model": "opus-5-5",
         "effort": "high", "ctx": "-", "state": "validated", "live": "idle", "report": "ready_for_review",
         "next": "-", "headline": "Built it"},
    ]))
elif args[:2] == ["stream", "show"]:
    print("# Ledger: " + args[2] + "\n\n## Next\n\nship")
elif args[:2] == ["todo", "done"]:
    if args[2] == "99":
        print("coord: no open todo #99", file=sys.stderr); sys.exit(1)
    print("todo #" + args[2] + " done")
elif args[:2] == ["project", "add"]:
    name = args[2]
    home = root / "projects" / name
    home.mkdir(parents=True)
    start = Path(os.environ["COORD_PROJECTS_DIR"]) / name
    start.mkdir(parents=True)
    (home / "project.json").write_text(json.dumps({"name": name, "writes": [args[4]], "start_dir": str(start)}))
    (start / "CLAUDE.md").write_text("# coord project\n\n## Project facts\n\n- What the project is:\n"
        "- Repos it writes: x\n- Environments, and which of them count as production:\n"
        "- Who pushes, merges and deploys:\n")
    print("project " + name)
else:
    print("ok " + " ".join(args))
"""

FAKE_COORDINATOR = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_COORD_LOG"], "a") as fh:
    fh.write(json.dumps({"coordinator": sys.argv[1:]}) + "\n")
print("started the coordinator in new Herdr workspace w7")
"""


def jl(*rows) -> str:
    return "".join(json.dumps(r) + "\n" for r in rows)


def transcript_rows() -> list[dict]:
    return [
        {"type": "user", "uuid": "u1", "timestamp": "2026-12-14T10:00:00Z", "message": {"content": "Start the spike"}},
        {
            "type": "assistant",
            "uuid": "a1",
            "requestId": "r1",
            "timestamp": "2026-12-14T10:00:05Z",
            "effort": "medium",
            "message": {
                "model": "claude-opus-5-5",
                "content": [
                    {"type": "thinking", "thinking": "secret"},
                    {"type": "text", "text": "Starting **now**."},
                    {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "coord task add x"}},
                ],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": 179990, "cache_creation_input_tokens": 0},
            },
        },
        {
            "type": "user",
            "uuid": "u2",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "created x"}]},
        },
        {"type": "user", "uuid": "u3", "isSidechain": True, "message": {"content": "subagent prompt"}},
        {"type": "user", "uuid": "u4", "isMeta": True, "message": {"content": "<local-command-caveat>x"}},
        {"type": "system", "uuid": "s1", "content": "hook output"},
    ]


@pytest.fixture
def herdr():
    fake = FakeHerdr()
    yield fake
    fake.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A coord root with projects alpha (writes ai-pro; coordinator + workers) and beta (writes other)."""
    root = tmp_path / "coord"
    pdir = root / "projects"
    repo_dir = tmp_path / "repos" / "ai-pro"
    repo_dir.mkdir(parents=True)
    (pdir / "alpha" / "streams" / "web").mkdir(parents=True)
    (pdir / "beta").mkdir(parents=True)
    (pdir / "repos.json").write_text(
        json.dumps(
            {
                "version": 1,
                "repos": {
                    "ai-pro": {"name": "ai-pro", "path": str(repo_dir), "kind": "repo", "shared_paths": ["uv.lock"]},
                    "other": {"name": "other", "path": str(tmp_path / "repos" / "other"), "kind": "monorepo"},
                },
            }
        )
    )
    (pdir / "alpha" / "project.json").write_text(
        json.dumps({"name": "alpha", "writes": ["ai-pro"], "description": "A"})
    )
    (pdir / "beta" / "project.json").write_text(json.dumps({"name": "beta", "writes": ["other"]}))
    wt = {
        "repo": "ai-pro",
        "mode": "edit",
        "worktree": str(repo_dir),
        "branch": "coord/t-run",
        "base_commit": "abc1234",
    }
    tasks = {
        "t-run": {
            "title": "Run",
            "state": "running",
            "worker": {"pane_id": "w1:p2", "launched": "2026-12-14T10:00:00-06:00"},
            "worktrees": [wt],
        },
        "t-dialog": {"title": "Dialog", "state": "running", "worker": {"pane_id": "w1:p3"}},
        "t-blocked": {"title": "Blocked", "state": "blocked", "worker": {"pane_id": "w1:p4"}},
        "t-done": {"title": "Done", "state": "validated", "worker": {"pane_id": "w1:p5", "status": "closed"}},
        "t-fail": {"title": "Fail", "state": "failed"},
        "t-plan": {"title": "Plan", "state": "planned"},
    }
    reg = {"coordinator": {"session_id": SESSION, "pane_id": "w1:p1"}, "tasks": tasks}
    (pdir / "alpha" / "registry.json").write_text(json.dumps(reg))
    (pdir / "beta" / "registry.json").write_text(json.dumps({"coordinator": {}, "tasks": {}}))
    (pdir / "alpha" / "todo.jsonl").write_text(
        jl(
            {"op": "add", "id": 1, "task": "t-run", "stream": "web", "text": "Push it", "cmd": "git push"},
            {"op": "add", "id": 2, "task": None, "stream": "web", "text": "Old"},
            {"op": "done", "id": 2, "ts": "2026-12-14"},
        )
    )
    (pdir / "alpha" / "streams" / "web" / "ledger.md").write_text(
        "# Ledger: web\n\n## Next\n\nBuild v1\n\n## State\n\nSpike validated\n\n## Decisions\n\n- A\n"
    )
    tdir = pdir / "alpha" / "tasks" / "t-run"
    tdir.mkdir(parents=True)
    (tdir / "result.md").write_text("# Result\nok")
    (tdir / "review.json").write_text(json.dumps({"verdict": "PASS"}))
    (pdir / "alpha" / "tasks" / "t-blocked").mkdir()
    (pdir / "alpha" / "tasks" / "t-blocked" / "status.json").write_text(json.dumps({"headline": "Which DB?"}))
    claude = tmp_path / "claude" / "projects" / "-home-x-coord-alpha"
    claude.mkdir(parents=True)
    (claude / f"{SESSION}.jsonl").write_text(jl(*transcript_rows()))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "coord").write_text(FAKE_COORD)
    (bindir / "coord-coordinator").write_text(FAKE_COORDINATOR)
    for f in bindir.iterdir():
        f.chmod(0o755)
    log = tmp_path / "coord.log"
    monkeypatch.setenv("FAKE_COORD_LOG", str(log))
    monkeypatch.setenv("COORD_PROJECTS_DIR", str(tmp_path / "start"))
    # the environment of a session started from a worker pane: the UI must drop these for coord
    monkeypatch.setenv("COORD_ROLE", "worker")
    monkeypatch.setenv("COORD_TASK", "web-ui-v1")
    monkeypatch.setenv("COORD_HOME", str(pdir / "alpha"))
    monkeypatch.delenv("HERDR_WORKSPACE_ID", raising=False)

    class W:
        pass

    w = W()
    w.root, w.tmp, w.log, w.bindir, w.repo_dir = root, tmp_path, log, bindir, repo_dir
    w.claude = claude.parent
    w.transcript = claude / f"{SESSION}.jsonl"
    w.calls = lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    w.audit = lambda: [json.loads(x) for x in (root / "web-audit.jsonl").read_text().splitlines()]
    return w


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
