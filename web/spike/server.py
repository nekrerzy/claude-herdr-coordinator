#!/usr/bin/env python3
"""Spike: a browser view and input on Herdr panes, plus one coord action (stdlib only).

Run inside a Herdr pane (HERDR_ENV=1):  python3 web/spike/server.py [--port 24290] [--project coord]

Auth (deliberate): binds 127.0.0.1 only, generates a random token at startup and prints a login URL.
Every endpoint, including the page itself, needs that token: as the HttpOnly cookie set by /login,
or as `Authorization: Bearer <token>`. /login is the only path that accepts the token in the query
string, and it rejects a wrong one. The Host header must name this server (DNS-rebinding guard), and
POSTs must be JSON with an X-Coord-Web header and a same-origin Origin (CSRF guard).

Input goes only to panes this server created (POST /api/spike/pane); other panes are read-only.
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import pty
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
COOKIE = "coord_web"
POLL_S = 0.1  # pane.get revision poll interval in poll mode
MAX_BODY = 64 * 1024

# xterm.js onData sequences -> Herdr logical key names (anything else is sent as text)
KEYMAP = {
    "\r": "enter",
    "\x1b": "esc",
    "\x7f": "backspace",
    "\t": "tab",
    "\x1b[Z": "shift+tab",
    "\x1b[A": "up",
    "\x1b[B": "down",
    "\x1b[C": "right",
    "\x1b[D": "left",
    "\x1bOA": "up",
    "\x1bOB": "down",
    "\x1bOC": "right",
    "\x1bOD": "left",
    "\x1b[H": "home",
    "\x1b[F": "end",
    "\x1b[5~": "pageup",
    "\x1b[6~": "pagedown",
    "\x1b[3~": "delete",
}
KEYMAP.update({chr(i): f"ctrl+{chr(i + 96)}" for i in range(1, 27) if chr(i) not in KEYMAP})


class HerdrError(Exception):
    pass


class Herdr:
    """Minimal client for Herdr's JSON-lines socket API (one connection per request)."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._n = 0
        self._lock = threading.Lock()

    def call(self, method: str, params: dict | None = None, timeout: float = 10) -> dict:
        with self._lock:
            self._n += 1
            rid = f"web-{self._n}"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(self.path)
            s.sendall((json.dumps({"id": rid, "method": method, "params": params or {}}) + "\n").encode())
            line = s.makefile("rb").readline()
        if not line:
            raise HerdrError(f"{method}: connection closed")
        msg = json.loads(line)
        if "error" in msg:
            err = msg["error"]
            raise HerdrError(f"{method}: {err.get('code')}: {err.get('message')}")
        return msg.get("result") or {}


class State:
    def __init__(self, args: argparse.Namespace) -> None:
        self.token = secrets.token_urlsafe(32)
        self.port = args.port
        self.project = args.project
        self.herdr = Herdr(args.socket)
        self.herdr_bin = os.environ.get("HERDR_BIN_PATH") or shutil.which("herdr") or "herdr"
        self.coord_bin = shutil.which("coord") or "coord"
        self.owned: dict[str, str] = {}  # pane_id -> tab_id, panes this server created (input allowed)
        self.scratch = Path(tempfile.mkdtemp(prefix="coord-web-spike-"))
        self.lock = threading.Lock()

    def coord(self, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("COORD_ROLE", "COORD_TASK")}
        if self.project:
            env["COORD_PROJECT"] = self.project
        return subprocess.run([self.coord_bin, *args], capture_output=True, text=True, timeout=timeout, env=env)


def coord_panes() -> dict[str, dict]:
    """pane_id -> {project, role, task} from every project's registry (read-only; the CLI owns writes)."""
    root = Path(os.environ.get("COORD_ROOT") or os.environ.get("COORD_HOME") or "~/.local/share/coord").expanduser()
    homes = sorted((root / "projects").glob("*/registry.json")) or [root / "registry.json"]
    out: dict[str, dict] = {}
    for reg_path in homes:
        try:
            reg = json.loads(reg_path.read_text())
        except (OSError, ValueError):
            continue
        project = reg_path.parent.name if reg_path.parent.parent.name == "projects" else None
        coord = reg.get("coordinator") or {}
        if coord.get("pane_id"):
            out[coord["pane_id"]] = {"project": project, "role": "coordinator", "task": None}
        for tid, task in (reg.get("tasks") or {}).items():
            w = task.get("worker") or {}
            if w.get("pane_id") and task.get("state") not in ("validated", "cancelled", "failed"):
                out[w["pane_id"]] = {"project": project, "role": "worker", "task": tid, "state": task.get("state")}
    return out


def split_input(data: str) -> list[dict]:
    """Turn an xterm.js onData chunk into ordered pane.send_input calls (text runs and logical keys)."""
    out: list[dict] = []
    buf = ""
    i = 0
    seqs = sorted(KEYMAP, key=len, reverse=True)
    while i < len(data):
        for seq in seqs:
            if data.startswith(seq, i):
                if buf:
                    out.append({"text": buf})
                    buf = ""
                out.append({"keys": [KEYMAP[seq]]})
                i += len(seq)
                break
        else:
            buf += data[i]
            i += 1
    if buf:
        out.append({"text": buf})
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "coord-web-spike"
    st: State  # set on the class at startup

    def log_message(self, fmt: str, *args) -> None:  # quieter: one line per request, no query strings
        sys.stderr.write(f"{self.command} {urlparse(self.path).path} {args[1] if len(args) > 1 else ''}\n")

    # ---------------------------------------------------------------- auth
    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.st.port}", f"localhost:{self.st.port}")

    def _authed(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].encode(), self.st.token.encode()):
            return True
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        val = cookie[COOKIE].value if COOKIE in cookie else ""
        return bool(val) and hmac.compare_digest(val.encode(), self.st.token.encode())

    def _post_ok(self) -> bool:
        origin = self.headers.get("Origin")
        same = origin in (None, f"http://127.0.0.1:{self.st.port}", f"http://localhost:{self.st.port}")
        return (
            same
            and self.headers.get("X-Coord-Web") == "1"
            and self.headers.get("Content-Type", "").startswith("application/json")
        )

    def _gate(self, post: bool = False) -> bool:
        if not self._host_ok():
            self._send(HTTPStatus.FORBIDDEN, {"error": "bad host"})
            return False
        if not self._authed():
            self._send(HTTPStatus.UNAUTHORIZED, {"error": "token required: open the login URL printed at startup"})
            return False
        if post and not self._post_ok():
            self._send(HTTPStatus.FORBIDDEN, {"error": "POST needs JSON, X-Coord-Web: 1 and a same-origin Origin"})
            return False
        return True

    # ------------------------------------------------------------- helpers
    def _send(self, code: int, body, ctype: str = "application/json", extra: dict | None = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json_body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("body too large")
        body = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("body must be a JSON object")
        return body

    # -------------------------------------------------------------- routes
    def do_GET(self) -> None:
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/login":
            if not self._host_ok():
                return self._send(HTTPStatus.FORBIDDEN, {"error": "bad host"})
            tok = (q.get("token") or [""])[0]
            if not hmac.compare_digest(tok.encode(), self.st.token.encode()):
                return self._send(HTTPStatus.FORBIDDEN, {"error": "wrong token"})
            cookie = f"{COOKIE}={self.st.token}; HttpOnly; SameSite=Strict; Path=/"
            return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        if not self._gate():
            return
        try:
            if url.path == "/":
                csp = (
                    "default-src 'none'; script-src 'self' https://cdn.jsdelivr.net; "
                    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; connect-src 'self'; img-src 'self'"
                )
                return self._send(
                    HTTPStatus.OK, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8",
                    {"Content-Security-Policy": csp},
                )
            if url.path == "/app.js":
                return self._send(HTTPStatus.OK, (HERE / "app.js").read_bytes(), "text/javascript; charset=utf-8")
            if url.path == "/api/panes":
                return self._send(HTTPStatus.OK, self._panes())
            if url.path == "/api/todos":
                r = self.st.coord("todo", "list", "--json")
                if r.returncode:
                    return self._send(HTTPStatus.BAD_GATEWAY, {"error": r.stderr.strip()})
                return self._send(HTTPStatus.OK, {"project": self.st.project, "todos": json.loads(r.stdout or "[]")})
            if url.path == "/api/stream":
                pane = (q.get("pane") or [""])[0]
                mode = (q.get("mode") or ["poll"])[0]
                cols = int((q.get("cols") or ["120"])[0])
                rows = int((q.get("rows") or ["40"])[0])
                return self._stream(pane, mode, cols, rows)
        except (HerdrError, OSError, ValueError, subprocess.SubprocessError) as e:
            return self._send(HTTPStatus.BAD_GATEWAY, {"error": str(e)})
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._gate(post=True):
            return
        path = urlparse(self.path).path
        try:
            body = self._json_body()
            if path == "/api/input":
                return self._input(body)
            if path == "/api/todo/done":
                n = int(body["n"])
                r = self.st.coord("todo", "done", str(n))
                code = HTTPStatus.OK if r.returncode == 0 else HTTPStatus.BAD_REQUEST
                return self._send(code, {"ok": r.returncode == 0, "out": (r.stdout + r.stderr).strip()})
            if path == "/api/spike/pane":
                return self._send(HTTPStatus.OK, self._create_pane(body.get("label") or "web-spike"))
            if path == "/api/spike/close":
                return self._send(HTTPStatus.OK, self._close_pane(str(body.get("pane") or "")))
        except (KeyError, ValueError, TypeError) as e:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        except (HerdrError, OSError, subprocess.SubprocessError) as e:
            return self._send(HTTPStatus.BAD_GATEWAY, {"error": str(e)})
        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    # ---------------------------------------------------------- operations
    def _panes(self) -> dict:
        panes = self.st.herdr.call("pane.list", {}).get("panes", [])
        roles = coord_panes()
        for p in panes:
            p["coord"] = roles.get(p["pane_id"])
            p["owned"] = p["pane_id"] in self.st.owned
        return {"panes": panes}

    def _input(self, body: dict) -> None:
        pane = str(body.get("pane") or "")
        if pane not in self.st.owned:
            msg = f"input refused: {pane!r} was not created by this server"
            return self._send(HTTPStatus.FORBIDDEN, {"error": msg})
        if "keys" in body:  # explicit logical keys from the dialog buttons
            keys = [str(k) for k in body["keys"]]
            self.st.herdr.call("pane.send_keys", {"pane_id": pane, "keys": keys})
            return self._send(HTTPStatus.OK, {"ok": True, "sent": [{"keys": keys}]})
        parts = split_input(str(body.get("data") or ""))
        for part in parts:
            self.st.herdr.call("pane.send_input", {"pane_id": pane, **part})
        self._send(HTTPStatus.OK, {"ok": True, "sent": parts})

    def _create_pane(self, label: str) -> dict:
        ws = os.environ.get("HERDR_WORKSPACE_ID")
        res = self.st.herdr.call(
            "tab.create", {"cwd": str(self.st.scratch), "label": label[:32], "focus": False, "workspace_id": ws}
        )
        pane = res["root_pane"]["pane_id"]
        tab = res["tab"]["tab_id"]
        with self.st.lock:
            self.st.owned[pane] = tab
        return {"pane": pane, "tab": tab, "cwd": str(self.st.scratch)}

    def _close_pane(self, pane: str) -> dict:
        with self.st.lock:
            tab = self.st.owned.pop(pane, None)
        if tab is None:
            raise ValueError(f"{pane!r} was not created by this server")
        self.st.herdr.call("tab.close", {"tab_id": tab})
        return {"closed": tab}

    # ------------------------------------------------------------- streams
    def _sse_start(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _sse(self, event: str, data: dict) -> None:
        self.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
        self.wfile.flush()

    def _stream(self, pane: str, mode: str, cols: int, rows: int) -> None:
        self.st.herdr.call("pane.get", {"pane_id": pane})  # 502 before the stream opens if the pane is unknown
        self._sse_start()
        try:
            if mode == "observe":
                self._stream_observe(pane, max(20, min(cols, 400)), max(5, min(rows, 200)))
            else:
                self._stream_poll(pane)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _stream_poll(self, pane: str) -> None:
        """Poll pane.get for the revision; on change, send the visible screen as ANSI (a full repaint)."""
        last = None
        while True:
            info = self.st.herdr.call("pane.get", {"pane_id": pane}).get("pane", {})
            rev = info.get("revision")
            if rev != last:
                t0 = time.monotonic()
                res = self.st.herdr.call(
                    "pane.read", {"pane_id": pane, "source": "visible", "format": "ansi", "strip_ansi": False}
                ).get("read", {})
                self._sse(
                    "frame",
                    {
                        "text": res.get("text", ""),
                        "revision": res.get("revision"),
                        "read_ms": round((time.monotonic() - t0) * 1000, 1),
                        "status": info.get("agent_status"),
                    },
                )
                last = rev
            else:
                self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
            time.sleep(POLL_S)

    def _stream_observe(self, pane: str, cols: int, rows: int) -> None:
        """Run `herdr terminal session observe` in a pty and relay its raw VT bytes (base64) to xterm.js."""
        cmd = [self.st.herdr_bin, "terminal", "session", "observe", pane, "--cols", str(cols), "--rows", str(rows)]
        pid, fd = pty.fork()
        if pid == 0:  # child
            os.environ["TERM"] = "xterm-256color"
            os.execvp(cmd[0], cmd)
        try:
            while True:
                r, _, _ = select.select([fd], [], [], 15)
                if not r:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    self._sse("end", {"reason": "observe exited"})
                    return
                self._sse("bytes", {"b64": base64.b64encode(data).decode()})
        finally:
            try:
                os.kill(pid, signal.SIGTERM)
                os.waitpid(pid, 0)
            except OSError:
                pass
            os.close(fd)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("COORD_PORT_BASE") or 24290))
    ap.add_argument("--project", default=os.environ.get("COORD_PROJECT") or "coord")
    ap.add_argument(
        "--socket",
        default=os.environ.get("HERDR_SOCKET_PATH") or str(Path("~/.config/herdr/herdr.sock").expanduser()),
    )
    args = ap.parse_args()
    st = State(args)
    Handler.st = st
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)  # loopback only, never 0.0.0.0
    srv.daemon_threads = True
    print(f"coord web spike on http://127.0.0.1:{args.port}  project={st.project}", flush=True)
    print(f"login: http://127.0.0.1:{args.port}/login?token={st.token}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for pane, tab in list(st.owned.items()):  # close the throwaway tabs this server opened
            try:
                st.herdr.call("tab.close", {"tab_id": tab})
                print(f"closed {tab} ({pane})")
            except (HerdrError, OSError) as e:
                print(f"could not close {tab}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
