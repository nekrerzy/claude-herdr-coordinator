"""Claude Code transcript (`~/.claude/projects/*/<session>.jsonl`) -> chat items, read incrementally.

Items the page draws:
  {"kind": "user",      "id", "ts", "text"}                         a message the user typed
  {"kind": "assistant", "id", "ts", "text"}                         the assistant's text
  {"kind": "tool",      "id", "ts", "name", "summary", "input"}     a tool call (a chip; input on expand)
  {"kind": "result",    "id", "ts", "tool_use_id", "text", "error"} a tool call's result (attached to its chip)
  {"kind": "event",     "id", "ts", "text"}                         a slash command, compaction, notification
  {"kind": "shell",     "id", "ts", "command"}                      a command the user ran with `!` in Claude Code
  {"kind": "shell_output", "id", "ts", "stdout", "stderr"}          that command's output (follows its "shell" item)

Sidechain (subagent) entries, meta entries, thinking and harness-injected text are left out. The reader keeps a
byte offset and never parses a partial last line: it waits until the line is complete.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

INPUT_MAX = 4000  # chars of a tool's input JSON kept for the expanded chip
RESULT_MAX = 2000  # chars of a tool result kept
TAIL_BYTES = 1_500_000  # initial load: only the transcript's tail
PAGE_BYTES = 500_000  # one older page, loaded when the user scrolls to the top
_TAG = re.compile(r"^\s*<([a-z][a-z0-9-]*)>")
_CMD = re.compile(r"<command-name>(.*?)</command-name>.*?(?:<command-args>(.*?)</command-args>)?", re.S)
SKIP_TAGS = {"local-command-caveat", "local-command-stdout", "local-command-stderr", "system-reminder"}
SHELL_MAX = 20_000  # chars of a `!` command's stdout / stderr kept
_CAVEAT = re.compile(r"<local-command-caveat>.*?</local-command-caveat>\s*", re.S)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _block(text: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    return m.group(1) if m else None


def _shell_text(s: str) -> str:
    s = _ANSI.sub("", s).strip("\n")
    return s if len(s) <= SHELL_MAX else s[:SHELL_MAX] + f"\n… ({len(s) - SHELL_MAX} more characters not kept)"


def context_window(model: str | None) -> int:
    """Same rule as coord's context_window: COORD_CONTEXT_WINDOW, else 200k for haiku-4-5, else 1M."""
    if os.environ.get("COORD_CONTEXT_WINDOW"):
        return int(os.environ["COORD_CONTEXT_WINDOW"])
    return 200_000 if model and "haiku-4-5" in model else 1_000_000


def find_transcript(claude_projects: Path, session_id: str | None) -> Path | None:
    if not session_id or not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id):
        return None
    hits = sorted(claude_projects.glob(f"*/{session_id}.jsonl"))
    return hits[0] if hits else None


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + f"… [{len(s) - n} more chars]"


def tool_summary(name: str, inp: dict) -> str:
    """One line for a tool chip: the description or the most telling argument."""
    if not isinstance(inp, dict):
        return ""
    for key in ("description", "command", "file_path", "path", "pattern", "url", "query", "prompt", "skill"):
        v = inp.get(key)
        if isinstance(v, str) and v.strip():
            return _clip(" ".join(v.split()), 120)
    for v in inp.values():
        if isinstance(v, str) and v.strip():
            return _clip(" ".join(v.split()), 120)
    return ""


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(b.get("text") or "")
            elif isinstance(b, dict):
                parts.append(f"[{b.get('type')}]")
        return "\n".join(parts)
    return ""


def _user_text(text: str, uid: str, ts: str | None) -> dict | None:
    """A user string: a typed message, or a harness insertion shown as an event or left out."""
    text = _CAVEAT.sub("", text)  # the caveat Claude Code puts before `!` commands is never shown
    if not text.strip():
        return None
    m = _TAG.match(text)
    if not m:
        return {"kind": "user", "id": uid, "ts": ts, "text": text}
    tag = m.group(1)
    if tag == "bash-input":
        return {"kind": "shell", "id": uid, "ts": ts, "command": (_block(text, "bash-input") or "").strip()}
    if tag in ("bash-stdout", "bash-stderr"):
        out, err = _block(text, "bash-stdout"), _block(text, "bash-stderr")
        return {
            "kind": "shell_output",
            "id": uid,
            "ts": ts,
            "stdout": _shell_text(out or ""),
            "stderr": _shell_text(err or ""),
        }
    if tag in SKIP_TAGS:
        return None
    if tag in ("command-name", "command-message"):
        c = _CMD.search(text)
        if c:
            args = (c.group(2) or "").strip()
            return {"kind": "event", "id": uid, "ts": ts, "text": f"ran {c.group(1).strip()} {args}".rstrip()}
        return None
    if tag == "task-notification":
        summary = re.search(r"<summary>(.*?)</summary>", text, re.S)
        label = summary.group(1).strip() if summary else "task notification"
        return {"kind": "event", "id": uid, "ts": ts, "text": _clip(label, 200)}
    return {"kind": "event", "id": uid, "ts": ts, "text": _clip(f"<{tag}> message", 200)}


def entry_items(entry: dict) -> list[dict]:
    """Chat items for one transcript entry (possibly none)."""
    if not isinstance(entry, dict) or entry.get("isSidechain") or entry.get("isMeta"):
        return []
    kind = entry.get("type")
    if kind not in ("user", "assistant"):
        return []
    uid = str(entry.get("uuid") or "")
    ts = entry.get("timestamp")
    msg = entry.get("message") or {}
    content = msg.get("content")
    if kind == "user" and entry.get("isCompactSummary"):
        return [{"kind": "event", "id": uid, "ts": ts, "text": "context compacted"}]
    out: list[dict] = []
    if isinstance(content, str):
        if kind == "user":
            item = _user_text(content, uid, ts)
            return [item] if item else []
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return []
    synthetic = msg.get("model") == "<synthetic>"
    for i, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        bid = f"{uid}:{i}"
        btype = block.get("type")
        if btype == "text":
            text = block.get("text") or ""
            if not text.strip():
                continue
            if kind == "user":
                item = _user_text(text, bid, ts)
                if item:
                    out.append(item)
            elif synthetic:
                out.append({"kind": "event", "id": bid, "ts": ts, "text": _clip(text, 300)})
            else:
                out.append({"kind": "assistant", "id": bid, "ts": ts, "text": text})
        elif btype == "tool_use" and kind == "assistant":
            inp = block.get("input") or {}
            out.append(
                {
                    "kind": "tool",
                    "id": str(block.get("id") or bid),
                    "ts": ts,
                    "name": str(block.get("name") or "tool"),
                    "summary": tool_summary(str(block.get("name")), inp),
                    "input": _clip(json.dumps(inp, indent=2, ensure_ascii=False), INPUT_MAX),
                    **(
                        {"command": _clip(inp["command"], INPUT_MAX)}
                        if isinstance(inp, dict) and isinstance(inp.get("command"), str)
                        else {}
                    ),
                }
            )
        elif btype == "tool_result" and kind == "user":
            out.append(
                {
                    "kind": "result",
                    "id": bid,
                    "ts": ts,
                    "tool_use_id": str(block.get("tool_use_id") or ""),
                    "text": _clip(_result_text(block.get("content")), RESULT_MAX),
                    "error": bool(block.get("is_error")),
                }
            )
    return out


def line_start(path: Path, tail_bytes: int, end: int | None = None) -> int:
    """The first line boundary at or after `end - tail_bytes` (end: the file size by default)."""
    try:
        with open(path, "rb") as fh:
            if end is None:
                end = fh.seek(0, os.SEEK_END)
            start = max(0, end - tail_bytes)
            if start == 0:
                return 0
            fh.seek(start - 1)
            if fh.read(1) == b"\n":
                return start
            fh.readline()  # drop the partial line the window starts in
            return min(fh.tell(), end)
    except OSError:
        return 0


def _prev_line_start(path: Path, end: int, chunk: int = 65536) -> int:
    """The start of the line that ends at byte `end` (a line boundary)."""
    with open(path, "rb") as fh:
        pos = end - 1  # skip the newline that ends the line
        while pos > 0:
            lo = max(0, pos - chunk)
            fh.seek(lo)
            i = fh.read(pos - lo).rfind(b"\n")
            if i >= 0:
                return lo + i + 1
            pos = lo
    return 0


def parse_lines(data: bytes) -> list[dict]:
    items: list[dict] = []
    for raw in data.splitlines():
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        items.extend(entry_items(entry))
    return items


def read_before(path: Path, end: int, max_bytes: int | None = None) -> tuple[list[dict], int]:
    """An older page: the items of the complete lines in [start, end), where start is a line boundary about
    max_bytes before end. Returns (items, start); start 0 means the beginning of the transcript."""
    max_bytes = PAGE_BYTES if max_bytes is None else max_bytes
    end = max(0, int(end))
    try:
        size = path.stat().st_size
    except OSError:
        return [], 0
    end = min(end, size)
    start = line_start(path, max_bytes, end)
    if start >= end > 0:  # one line longer than a page: take that whole line, so paging always moves back
        start = _prev_line_start(path, end)
    with open(path, "rb") as fh:
        fh.seek(start)
        data = fh.read(end - start)
    return parse_lines(data), start


class TranscriptReader:
    """Incremental reader of one transcript: complete lines only, plus the model/effort/context coord computes."""

    def __init__(self, path: Path, tail_bytes: int | None = None) -> None:
        tail_bytes = TAIL_BYTES if tail_bytes is None else tail_bytes
        self.path = path
        self.model: str | None = None
        self.effort: str | None = None
        self.context: dict | None = None
        self.start = line_start(path, tail_bytes)  # first byte of the window; older pages end here
        self.pos = self.start

    def read_new(self) -> list[dict]:
        """Items from lines completed since the last call (the first call reads the tail window)."""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.pos)
                data = fh.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []  # nothing complete yet: a partial line waits for its newline
        self.pos += end + 1
        items: list[dict] = []
        for raw in data[: end + 1].splitlines():
            if not raw.strip():
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            self._observe(entry)
            items.extend(entry_items(entry))
        return items

    def _observe(self, entry: dict) -> None:
        """Track model, effort and context use the way coord's observe_session does."""
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
            return
        msg = entry.get("message") or {}
        if msg.get("model") and msg.get("model") != "<synthetic>":
            self.model = msg["model"]
            self.effort = entry.get("effort")
        usage = msg.get("usage")
        if usage and entry.get("requestId"):
            tokens = sum(
                int(usage.get(k) or 0)
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            )
            self.context = {"tokens": tokens, "window": context_window(self.model)}

    def info(self) -> dict:
        ctx = self.context
        pct = round(100 * ctx["tokens"] / ctx["window"]) if ctx and ctx["window"] else None
        return {"model": self.model, "effort": self.effort, "context": ctx, "context_pct": pct}
