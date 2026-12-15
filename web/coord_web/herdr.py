"""Herdr access: the JSON-lines socket client, xterm key mapping, dialog parsing and the observe stream."""

from __future__ import annotations

import base64
import json
import os
import re
import select
import socket
import subprocess
import threading
from collections.abc import Iterator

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
_SEQS = sorted(KEYMAP, key=len, reverse=True)

# Keys the page may send as named keys (dialog buttons, terminal toolbar). Digits go as text.
ALLOWED_KEYS = {"enter", "esc", "up", "down", "left", "right", "tab", "shift+tab", "backspace", "ctrl+c"}


class HerdrError(Exception):
    pass


class Herdr:
    """Minimal client for Herdr's JSON-lines socket API (one connection per request).

    `path` may be a filesystem path or, on Linux, an abstract socket name starting with NUL (tests use that).
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._n = 0
        self._lock = threading.Lock()

    def call(self, method: str, params: dict | None = None, timeout: float = 10) -> dict:
        with self._lock:
            self._n += 1
            rid = f"web-{self._n}"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(self.path)
                s.sendall((json.dumps({"id": rid, "method": method, "params": params or {}}) + "\n").encode())
                line = s.makefile("rb").readline()
        except OSError as e:
            raise HerdrError(f"{method}: {e}") from e
        if not line:
            raise HerdrError(f"{method}: connection closed")
        try:
            msg = json.loads(line)
        except ValueError as e:
            raise HerdrError(f"{method}: bad reply") from e
        if "error" in msg:
            err = msg["error"] or {}
            raise HerdrError(f"{method}: {err.get('code')}: {err.get('message')}")
        return msg.get("result") or {}

    # Convenience wrappers (field names from Herdr's API schema, protocol 22)
    def panes(self) -> list[dict]:
        return self.call("pane.list").get("panes", [])

    def pane(self, pane_id: str) -> dict:
        return self.call("pane.get", {"pane_id": pane_id}).get("pane", {})

    def read(self, pane_id: str, fmt: str = "text", source: str = "visible") -> dict:
        params = {"pane_id": pane_id, "source": source, "format": fmt, "strip_ansi": fmt == "text"}
        return self.call("pane.read", params).get("read", {})

    def send_text(self, pane_id: str, text: str) -> None:
        self.call("pane.send_input", {"pane_id": pane_id, "text": text})

    def send_keys(self, pane_id: str, keys: list[str]) -> None:
        self.call("pane.send_keys", {"pane_id": pane_id, "keys": keys})

    def workspaces(self) -> list[dict]:
        return self.call("workspace.list").get("workspaces", [])


def split_input(data: str) -> list[dict]:
    """Turn an xterm.js onData chunk into ordered pane.send_input calls (text runs and logical keys)."""
    out: list[dict] = []
    buf = ""
    i = 0
    while i < len(data):
        for seq in _SEQS:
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


# A Claude Code dialog option: "❯ 1. Yes" (selected) or "  2. No, and tell Claude …"
_OPTION = re.compile(r"^\s*[│|]?\s*(?P<sel>[❯>›])?\s*(?P<n>[1-9])[.)]\s+(?P<label>\S.*?)\s*[│|]?\s*$")


def parse_dialog(text: str, tail: int = 24) -> dict:
    """The dialog part of a pane's visible text: its last non-empty lines, the numbered options and the selected one.

    Claude Code draws permission and question dialogs as a numbered list with a `❯` marker on the selected
    option. Only the last block of consecutive numbered lines counts (older numbered lists scroll above it).
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    shown = lines[-tail:]
    options: list[dict] = []
    block: list[dict] = []
    for ln in shown:  # the last run 1, 2, 3 … (wrapped label lines may sit between options)
        m = _OPTION.match(ln)
        if not m:
            continue
        n = int(m.group("n"))
        if n == 1:
            block = []
        elif not block or n != block[-1]["n"] + 1:
            block = []
            continue
        block.append({"n": n, "label": m.group("label").strip(), "selected": bool(m.group("sel"))})
        if len(block) >= 2:
            options = block
    selected = next((o["n"] for o in options if o["selected"]), 1 if options else None)
    return {"lines": shown, "options": options, "selected": selected}


def keys_for_option(dialog: dict, n: int) -> list[str]:
    """Arrow keys from the selected option to option n, then enter (the path verified live with Herdr)."""
    nums = [o["n"] for o in dialog.get("options", [])]
    if n not in nums:
        raise ValueError(f"option {n} is not on the dialog (options: {nums or 'none'})")
    cur = dialog.get("selected") or 1
    step = "down" if n > cur else "up"
    return [step] * abs(n - cur) + ["enter"]


def observe_chunks(proc: subprocess.Popen, idle: float | None = None) -> Iterator[bytes]:
    """Unwrap `herdr terminal session observe` output: JSON lines `{"bytes": "<base64>"}` become raw VT bytes.

    A line that is not JSON is passed through as it is. A JSON line with an `error` ends the stream. With `idle`
    set, an empty chunk is yielded after that many quiet seconds, so the caller can write a keepalive and find out
    that its client has gone (a blocking read would never notice).
    """
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    buf = b""
    while True:
        ready, _, _ = select.select([fd], [], [], idle)
        if not ready:
            yield b""
            continue
        data = os.read(fd, 65536)
        if not data:
            break
        buf += data
        *lines, buf = buf.split(b"\n")
        for line in lines:
            yield from _unwrap(line + b"\n")
    if buf.strip():
        yield from _unwrap(buf)


def _unwrap(line: bytes) -> Iterator[bytes]:
    s = line.strip()
    if not s:
        return
    try:
        msg = json.loads(s)
    except ValueError:
        yield line
        return
    if isinstance(msg, dict):
        if "bytes" in msg:
            yield base64.b64decode(msg["bytes"] or "")
        elif "error" in msg:
            raise HerdrError(f"observe: {msg['error']}")
