#!/usr/bin/env python3
"""Offline smoke test for server.py: a fake Herdr socket and a fake `coord` on PATH; no real Herdr or coord.

Checks the auth gate on every endpoint, the input allowlist, key mapping, the todo action's command line and
environment, and one poll-mode frame. Run: python3 web/spike/smoke_test.py [port]
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("COORD_PORT_BASE") or 24290) + 1
CALLS: list[dict] = []


class FakeHerdr(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        req = json.loads(self.rfile.readline())
        CALLS.append(req)
        m, p = req["method"], req.get("params") or {}
        pane = {"pane_id": "w9:p1", "tab_id": "w9:t1", "terminal_id": "t1", "revision": 3, "agent_status": "idle"}
        results = {
            "pane.list": {"type": "pane_list", "panes": [pane]},
            "pane.get": {"type": "pane_info", "pane": pane},
            "pane.read": {"type": "pane_read", "read": {"text": "\x1b[31mhello\x1b[0m\nworld", "revision": 3}},
            "tab.create": {"type": "tab_created", "tab": {"tab_id": "w9:t7"}, "root_pane": {"pane_id": "w9:p7"}},
        }
        res = results.get(m, {"type": "ok"})
        if m == "pane.get" and p.get("pane_id") == "nope":
            self.wfile.write(json.dumps({"id": req["id"], "error": {"code": "not_found", "message": "x"}}).encode())
        else:
            self.wfile.write((json.dumps({"id": req["id"], "result": res}) + "\n").encode())


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="web-spike-smoke-", dir=os.environ.get("TMPDIR")))
    os.chdir(tmp)  # relative socket path: TMPDIR paths can exceed the AF_UNIX limit
    sock = "herdr.sock"
    fake = socketserver.ThreadingUnixStreamServer(sock, FakeHerdr)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    bindir = tmp / "bin"
    bindir.mkdir()
    coord_log = tmp / "coord.log"
    (bindir / "coord").write_text(
        "#!/bin/sh\n"
        f'echo "$* | COORD_PROJECT=$COORD_PROJECT COORD_ROLE=${{COORD_ROLE:-unset}}" >> {coord_log}\n'
        'if [ "$1 $2" = "todo list" ]; then echo \'[{"id": 7, "text": "spike test", "stream": "web-ui"}]\'; '
        'else echo "todo #$3 done: spike test"; fi\n'
    )
    (bindir / "coord").chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HERDR_SOCKET_PATH": sock}
    env.update({"COORD_ROLE": "worker", "HERDR_WORKSPACE_ID": "w9"})
    srv = subprocess.Popen(
        [sys.executable, str(HERE / "server.py"), "--port", str(PORT), "--project", "coord"],
        env=env, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    fails = 0
    try:
        srv.stdout.readline()
        token = srv.stdout.readline().split("token=", 1)[1].strip()
        host = f"127.0.0.1:{PORT}"

        def req(method, path, body=None, headers=None, read=True):
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
            h = {"Host": host, **(headers or {})}
            c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
            r = c.getresponse()
            data = r.read() if read else r.read(400)
            c.close()
            return r, data

        def check(name, cond, extra=""):
            nonlocal fails
            fails += not cond
            print(f"{'PASS' if cond else 'FAIL'} {name} {extra}")

        auth = {"Authorization": f"Bearer {token}"}
        post = {**auth, "Content-Type": "application/json", "X-Coord-Web": "1", "Origin": f"http://{host}"}
        for path in ("/", "/app.js", "/api/panes", "/api/todos", "/api/stream?pane=w9:p1"):
            check(f"GET {path} without token -> 401", req("GET", path)[0].status == 401)
        for path in ("/api/input", "/api/todo/done", "/api/spike/pane", "/api/spike/close"):
            r, _ = req("POST", path, {}, {"Content-Type": "application/json", "X-Coord-Web": "1"})
            check(f"POST {path} without token -> 401", r.status == 401)
        check("wrong Bearer -> 401", req("GET", "/api/panes", headers={"Authorization": "Bearer x"})[0].status == 401)
        check("bad Host -> 403", req("GET", "/api/panes", headers={**auth, "Host": "evil.test"})[0].status == 403)
        check("login wrong token -> 403", req("GET", "/login?token=nope")[0].status == 403)
        r, _ = req("GET", f"/login?token={token}")
        cookie = r.getheader("Set-Cookie", "")
        check("login right token -> 303 + HttpOnly SameSite=Strict cookie", r.status == 303
              and "HttpOnly" in cookie and "SameSite=Strict" in cookie)
        ck = {"Cookie": cookie.split(";")[0]}
        check("cookie auth works", req("GET", "/api/panes", headers=ck)[0].status == 200)
        r, body = req("GET", "/", headers=ck)
        check("page served with CSP", r.status == 200 and "script-src" in r.getheader("Content-Security-Policy", ""))
        check("POST without X-Coord-Web -> 403",
              req("POST", "/api/input", {"pane": "w9:p1"}, {**auth, "Content-Type": "application/json"})[0].status
              == 403)
        check("POST cross-origin -> 403",
              req("POST", "/api/input", {"pane": "w9:p1"}, {**post, "Origin": "http://evil.test"})[0].status == 403)
        r, body = req("POST", "/api/input", {"pane": "w9:p1", "data": "x"}, post)
        check("input to a pane not created here -> 403", r.status == 403, body.decode()[:80])
        r, body = req("POST", "/api/spike/pane", {}, post)
        check("create throwaway pane", r.status == 200 and json.loads(body)["pane"] == "w9:p7")
        CALLS.clear()
        r, body = req("POST", "/api/input", {"pane": "w9:p7", "data": "ls\r\x1b[B\x03"}, post)
        sent = [(c["method"], c["params"]) for c in CALLS]
        want = [
            ("pane.send_input", {"pane_id": "w9:p7", "text": "ls"}),
            ("pane.send_input", {"pane_id": "w9:p7", "keys": ["enter"]}),
            ("pane.send_input", {"pane_id": "w9:p7", "keys": ["down"]}),
            ("pane.send_input", {"pane_id": "w9:p7", "keys": ["ctrl+c"]}),
        ]
        check("input to own pane: text + enter/down/ctrl+c in order", r.status == 200 and sent == want, str(sent))
        r, body = req("GET", "/api/todos", headers=ck)
        check("todos listed", r.status == 200 and json.loads(body)["todos"][0]["id"] == 7)
        r, body = req("POST", "/api/todo/done", {"n": 7}, post)
        line = coord_log.read_text().splitlines()[-1]
        check("todo done runs `coord todo done 7` as coord project, COORD_ROLE dropped",
              r.status == 200 and line == "todo done 7 | COORD_PROJECT=coord COORD_ROLE=unset", line)
        check("stream unknown pane -> 502", req("GET", "/api/stream?pane=nope", headers=ck)[0].status == 502)
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        c.request("GET", "/api/stream?pane=w9:p1&mode=poll", headers={"Host": host, **ck})
        r = c.getresponse()
        first = r.fp.readline() + r.fp.readline()
        c.close()
        check("poll stream sends an ANSI frame", b"event: frame" in first and b"\\u001b[31mhello" in first)
        r, _ = req("POST", "/api/spike/close", {"pane": "w9:p1"}, post)
        check("close refuses a pane not created here", r.status == 400)
        r, _ = req("POST", "/api/spike/close", {"pane": "w9:p7"}, post)
        check("close own pane -> tab.close", r.status == 200 and CALLS[-1]["method"] == "tab.close")
        ss = subprocess.run(["ss", "-ltnH", f"sport = :{PORT}"], capture_output=True, text=True).stdout
        local = [line.split()[3] for line in ss.splitlines() if line.strip()]  # local address column
        check("listens on 127.0.0.1 only", local == [f"127.0.0.1:{PORT}"], str(local))
        with socket.socket() as s:
            s.settimeout(1)
            try:
                lan = subprocess.run(["hostname", "-i"], capture_output=True, text=True).stdout.split()
                ip = next((a for a in lan if not a.startswith("127.") and ":" not in a), None)
                refused = ip is None or s.connect_ex((ip, PORT)) != 0
            except OSError:
                refused = True
        check("not reachable on a non-loopback address", refused)
    finally:
        srv.terminate()
        srv.wait(5)
        fake.shutdown()
    print(f"{'ALL PASS' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
