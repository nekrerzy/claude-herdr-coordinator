#!/usr/bin/env python3
"""coord web UI: a local browser front end over coord, its Claude Code transcripts and Herdr (stdlib only).

Run it yourself (not as a coord worker), from a Herdr pane so it can reach the Herdr socket:

    python3 web/coord_web/server.py [--port 24290]

Auth decision (deliberate; this page types into agents that hold repo and cloud credentials):
- binds 127.0.0.1 only; the Host header must be 127.0.0.1:<port> or localhost:<port> (DNS-rebinding guard);
- a random login token is printed at startup and works once: /login?token=… exchanges it for a separate random
  session secret in an `HttpOnly; SameSite=Strict` cookie. Every other path, the page and its files included,
  needs that cookie. Press Enter in the server's terminal for a fresh one-time login URL;
- POSTs need `Content-Type: application/json`, `X-Coord-Web: 1` and a same-origin `Origin` (CSRF guard);
- the page is served with a CSP: scripts from this server only, no inline script, no framing;
- input goes only to panes that are a coordinator or an active worker in some project's registry;
- every input and every command is appended to <coord root>/web-audit.jsonl (bodies cut at 200 chars).
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

if __package__ in (None, ""):  # run as a script: python3 web/coord_web/server.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coord_web.app import App, Config, Refused  # noqa: E402
from coord_web.herdr import HerdrError, observe_chunks  # noqa: E402
from coord_web.state import coord_root  # noqa: E402
from coord_web.transcript import TranscriptReader, find_transcript  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "coord_web"
MAX_BODY = 64 * 1024
POLL_S = 0.1  # terminal poll mode: pane.get revision interval
CHAT_POLL_S = 0.5
KEEPALIVE_S = 15
OBSERVE_IDLE_S = 5  # observe mode: keepalive after this many quiet seconds
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
    "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".woff2": "font/woff2",
}


class Auth:
    """The one-time login token and the session secrets it was exchanged for."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.login_token = secrets.token_urlsafe(32)
        self.sessions: set[str] = set()

    def new_login(self) -> str:
        with self._lock:
            self.login_token = secrets.token_urlsafe(32)
            return self.login_token

    def exchange(self, token: str) -> str | None:
        with self._lock:
            if not self.login_token or not hmac.compare_digest(token.encode(), self.login_token.encode()):
                return None
            self.login_token = ""  # once
            sid = secrets.token_urlsafe(32)
            self.sessions.add(sid)
            return sid

    def valid(self, sid: str) -> bool:
        with self._lock:
            return any(hmac.compare_digest(sid.encode(), s.encode()) for s in self.sessions)


class Handler(BaseHTTPRequestHandler):
    server_version = "coord-web"
    sys_version = ""
    app: App
    auth: Auth
    port: int

    def log_message(self, fmt: str, *args) -> None:  # one line per request, never the query string (the token)
        code = args[1] if len(args) > 1 else ""
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.command} {urlparse(self.path).path} {code}\n")

    # ------------------------------------------------------------------ auth
    def _origins(self) -> tuple[str, str]:
        return f"127.0.0.1:{self.port}", f"localhost:{self.port}"

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self._origins()

    def _authed(self) -> bool:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
        except Exception:  # a malformed Cookie header is simply not authenticated
            return False
        sid = cookie[COOKIE].value if COOKIE in cookie else ""
        return bool(sid) and self.auth.valid(sid)

    def _post_ok(self) -> bool:
        origin = self.headers.get("Origin") or ""
        site = self.headers.get("Sec-Fetch-Site")
        return (
            origin in tuple(f"http://{o}" for o in self._origins())
            and site in (None, "same-origin")
            and self.headers.get("X-Coord-Web") == "1"
            and self.headers.get("Content-Type", "").split(";")[0].strip() == "application/json"
        )

    def _gate(self, post: bool = False) -> bool:
        if not self._host_ok():
            self._send(HTTPStatus.FORBIDDEN, {"error": "bad Host header"})
            return False
        if not self._authed():
            self._send(HTTPStatus.UNAUTHORIZED, {"error": "not logged in: open the login URL the server printed"})
            return False
        if post and not self._post_ok():
            self._send(HTTPStatus.FORBIDDEN, {"error": "POST needs JSON, X-Coord-Web: 1 and a same-origin Origin"})
            return False
        return True

    # --------------------------------------------------------------- helpers
    def _send(self, code: int, body, ctype: str = "application/json", extra: dict | None = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _text(self, text: str) -> None:
        self._send(HTTPStatus.OK, text.encode(), "text/plain; charset=utf-8")

    def _json_body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise Refused("body too large", 413)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError as e:
            raise Refused("body is not JSON") from e
        if not isinstance(body, dict):
            raise Refused("body must be a JSON object")
        return body

    def _static(self, name: str) -> None:
        path = (STATIC / name).resolve()
        if STATIC.resolve() not in path.parents or not path.is_file():
            return self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        extra = {"Content-Security-Policy": CSP} if path.suffix == ".html" else None
        self._send(HTTPStatus.OK, path.read_bytes(), TYPES.get(path.suffix, "application/octet-stream"), extra)

    # ---------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: C901 - a flat route table reads best here
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        if url.path == "/login":
            if not self._host_ok():
                return self._send(HTTPStatus.FORBIDDEN, {"error": "bad Host header"})
            sid = self.auth.exchange(q.get("token", ""))
            if not sid:
                return self._send(HTTPStatus.FORBIDDEN, {"error": "login link already used or wrong"})
            self.app.audit.log("login")
            cookie = f"{COOKIE}={sid}; HttpOnly; SameSite=Strict; Path=/"
            return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        if not self._gate():
            return
        try:
            if not parts:
                return self._static("index.html")
            if parts[0] == "static" and len(parts) >= 2:
                return self._static("/".join(parts[1:]))
            if parts[0] != "api":
                return self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            route = parts[1:]
            if route == ["overview"]:
                return self._send(HTTPStatus.OK, self.app.overview())
            if route == ["repos"]:
                return self._send(HTTPStatus.OK, self.app.repos())
            if route == ["panes"]:
                return self._send(HTTPStatus.OK, self._panes())
            if len(route) == 2 and route[0] == "project":
                return self._send(HTTPStatus.OK, self.app.project_view(route[1]))
            if len(route) == 4 and route[0] == "project" and route[2:] == ["chat", "older"]:
                return self._send(
                    HTTPStatus.OK, self.app.chat_older(route[1], q.get("session", ""), int(q.get("before") or 0))
                )
            if len(route) == 3 and route[0] == "project" and route[2] == "chat":
                return self._chat_stream(route[1])
            if len(route) == 4 and route[0] == "project" and route[2] == "stream":
                return self._text(self.app.stream_show(route[1], route[3]))
            if (
                len(route) == 5
                and route[0] == "project"
                and route[2] == "task"
                and route[4] in ("result", "review", "diff")
            ):
                return self._text(self.app.task_text(route[1], route[3], route[4]))
            if route == ["dialog"]:
                return self._send(HTTPStatus.OK, self.app.dialog(q.get("pane", "")))
            if route == ["term"]:
                return self._term_stream(q.get("pane", ""), q.get("mode", "observe"), q)
        except KeyError as e:
            return self._send(HTTPStatus.NOT_FOUND, {"error": str(e).strip("'\"")})
        except Refused as e:
            return self._send(e.status, {"error": str(e)})
        except (HerdrError, OSError, subprocess.SubprocessError, ValueError) as e:
            return self._send(HTTPStatus.BAD_GATEWAY, {"error": str(e)})
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._gate(post=True):
            return
        route = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p][1:]
        app = self.app
        try:
            body = self._json_body()
            if len(route) == 3 and route[0] == "project":
                name, action = route[1], route[2]
                if action == "send":
                    return self._send(HTTPStatus.OK, app.send_chat(name, str(body.get("text") or "")))
                if action == "todo-done":
                    return self._send(HTTPStatus.OK, app.todo_done(name, body.get("n")))
                if action == "start":
                    return self._send(HTTPStatus.OK, app.start_coordinator(name))
                if action == "ask":
                    return self._send(
                        HTTPStatus.OK, app.ask(name, str(body.get("writer") or ""), str(body.get("text") or ""))
                    )
            if route == ["input"]:
                return self._send(
                    HTTPStatus.OK, app.input(str(body.get("pane") or ""), body.get("data"), body.get("keys"))
                )
            if route == ["answer"]:
                return self._send(HTTPStatus.OK, app.answer(str(body.get("pane") or ""), int(body.get("option"))))
            if route == ["repos", "register"]:
                return self._send(
                    HTTPStatus.OK,
                    app.repo_register(
                        body.get("from") or None,
                        str(body.get("name") or ""),
                        str(body.get("path") or ""),
                        str(body.get("kind") or "repo"),
                        body.get("shared") or [],
                    ),
                )
            if route == ["new-project", "plan"]:
                return self._send(HTTPStatus.OK, app.plan_project(body))
            if route == ["new-project", "create"]:
                return self._send(HTTPStatus.OK, app.create_project(body))
        except Refused as e:
            return self._send(e.status, {"error": str(e)})
        except KeyError as e:
            return self._send(HTTPStatus.NOT_FOUND, {"error": str(e).strip("'\"")})
        except (TypeError, ValueError) as e:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        except (HerdrError, OSError, subprocess.SubprocessError) as e:
            return self._send(HTTPStatus.BAD_GATEWAY, {"error": str(e)})
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _panes(self) -> dict:
        """The panes the UI may open: every coordinator and active worker, with Herdr's live status."""
        panes = self.app.panes() or {}
        out = []
        for pane_id, role in sorted(self.app.store.pane_roles().items(), key=lambda kv: (kv[1]["project"], kv[0])):
            p = panes.get(pane_id) or {}
            out.append({"pane": pane_id, **role, "status": p.get("agent_status"), "live": bool(p)})
        return {"panes": out}

    # --------------------------------------------------------------- streams
    def _sse_start(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _sse(self, event: str, data) -> None:
        self.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
        self.wfile.flush()

    def _keepalive(self) -> None:
        self.wfile.write(b": keepalive\n\n")
        self.wfile.flush()

    def _chat_stream(self, name: str) -> None:
        """Chat items from the coordinator's transcript as it grows, plus its live status (busy, dialog)."""
        app = self.app
        app.store.check_project(name)
        self._sse_start()
        reader: TranscriptReader | None = None
        session = None
        last_status = None
        last_write = time.monotonic()
        try:
            while True:
                sid = (app.store.registry(name).get("coordinator") or {}).get("session_id")
                if sid != session or reader is None:
                    path = find_transcript(app.cfg.claude_projects, sid)
                    if path:
                        reader, session = TranscriptReader(path), sid
                        self._sse("reset", {"session_id": sid, "start": reader.start})
                    else:
                        reader, session = None, sid
                items = reader.read_new() if reader else []
                status = app.coordinator_status(name, app.panes())
                info = reader.info() if reader else {}
                if items:
                    self._sse("items", {"items": items, "info": info})
                    last_write = time.monotonic()
                if status != last_status:
                    self._sse("status", {"status": status, "info": info})
                    last_status = status
                    last_write = time.monotonic()
                if time.monotonic() - last_write > KEEPALIVE_S:
                    self._keepalive()
                    last_write = time.monotonic()
                time.sleep(CHAT_POLL_S)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _term_stream(self, pane: str, mode: str, q: dict) -> None:
        app = self.app
        role = app.allowed(pane)
        cols = max(20, min(int(q.get("cols") or 120), 400))
        rows = max(5, min(int(q.get("rows") or 40), 200))
        app.herdr.pane(pane)  # 502 before the stream opens if Herdr does not know the pane
        self._sse_start()
        try:
            self._sse("hello", {"pane": pane, **role})
            if mode == "observe" and self._stream_observe(pane, cols, rows):
                return
            self._stream_poll(pane)
        except (BrokenPipeError, ConnectionResetError):
            return
        except HerdrError as e:  # the pane closed, or Herdr went away
            try:
                self._sse("end", {"reason": str(e)})
            except OSError:
                pass

    def _stream_observe(self, pane: str, cols: int, rows: int) -> bool:
        """Relay `herdr terminal session observe` (JSON lines of base64 VT bytes, unwrapped). False: fall back."""
        cmd = [self.app.cfg.herdr_bin, "terminal", "session", "observe", pane, "--cols", str(cols), "--rows", str(rows)]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        except OSError as e:
            self._sse("mode", {"mode": "poll", "reason": f"observe unavailable: {e}"})
            return False
        got = False
        try:
            self._sse("mode", {"mode": "observe"})
            for chunk in observe_chunks(proc, idle=OBSERVE_IDLE_S):
                if not chunk:  # quiet pane: a keepalive is how a closed browser tab is noticed
                    self._keepalive()
                    continue
                got = True
                self._sse("bytes", {"b64": base64.b64encode(chunk).decode()})
            err = (proc.stderr.read() or b"").decode(errors="replace").strip() if proc.stderr else ""
            if got:
                self._sse("end", {"reason": f"observe ended {err}".strip()})
                return True
            self._sse("mode", {"mode": "poll", "reason": f"observe gave no output {err[:200]}".strip()})
            return False
        except HerdrError as e:
            self._sse("mode", {"mode": "poll", "reason": str(e)})
            return False
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def _stream_poll(self, pane: str) -> None:
        """Poll pane.get for the revision; on change, send the visible screen as ANSI (a full repaint)."""
        app = self.app
        last = None
        last_write = time.monotonic()
        while True:
            info = app.herdr.pane(pane)
            rev = info.get("revision")
            if rev != last:
                res = app.herdr.read(pane, "ansi")
                self._sse("frame", {"text": res.get("text", ""), "status": info.get("agent_status")})
                last = rev
                last_write = time.monotonic()
            elif time.monotonic() - last_write > KEEPALIVE_S:
                self._keepalive()
                last_write = time.monotonic()
            time.sleep(POLL_S)


def build(cfg: Config) -> tuple[ThreadingHTTPServer, App, Auth]:
    app = App(cfg)
    auth = Auth()
    handler = type("BoundHandler", (Handler,), {"app": app, "auth": auth, "port": cfg.port})
    srv = ThreadingHTTPServer(("127.0.0.1", cfg.port), handler)  # loopback only, never 0.0.0.0
    srv.daemon_threads = True
    return srv, app, auth


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("COORD_WEB_PORT") or 24290))
    ap.add_argument(
        "--socket",
        default=os.environ.get("HERDR_SOCKET_PATH") or str(Path("~/.config/herdr/herdr.sock").expanduser()),
    )
    ap.add_argument("--root", default=None, help="coord root (default: COORD_ROOT, or ~/.local/share/coord)")
    args = ap.parse_args(argv)
    if os.environ.get("COORD_ROLE") == "worker":
        sys.exit("coord web refuses to run as a coord worker: start it yourself in a Herdr pane")
    cfg = Config(root=Path(args.root).expanduser() if args.root else coord_root(), socket=args.socket, port=args.port)
    srv, app, auth = build(cfg)
    url = f"http://127.0.0.1:{cfg.port}"
    print(f"coord web on {url}  root={cfg.root}  audit={cfg.audit_path}", flush=True)
    print(f"login (works once): {url}/login?token={auth.login_token}", flush=True)
    if sys.stdin and sys.stdin.isatty():
        print("press Enter here for a new one-time login link", flush=True)

        def relogin() -> None:
            for _ in sys.stdin:
                print(f"login (works once): {url}/login?token={auth.new_login()}", flush=True)

        threading.Thread(target=relogin, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
