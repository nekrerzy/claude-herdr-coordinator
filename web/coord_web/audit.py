"""Append-only audit log of everything the UI types or runs (JSON lines, one object per action)."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

TEXT_MAX = 200  # message bodies are cut to this many chars in the log
READ_DEDUPE_S = 600  # a read-only command with the same argv is logged at most once per 10 minutes


def clip(value, n: int = TEXT_MAX):
    if isinstance(value, str) and len(value) > n:
        return value[:n] + f"… [{len(value) - n} more chars]"
    if isinstance(value, list):
        return [clip(v, n) for v in value]
    if isinstance(value, dict):
        return {k: clip(v, n) for k, v in value.items()}
    return value


class Audit:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._reads: dict[str, float] = {}

    def log(self, action: str, **fields) -> None:
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "action": action, **clip(fields)}
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line.encode())
            finally:
                os.close(fd)

    def log_read(self, argv: list[str], **fields) -> None:
        """A read-only command: logged like the rest, but the same argv only once per READ_DEDUPE_S."""
        key = json.dumps(argv)
        now = time.monotonic()
        with self._lock:
            last = self._reads.get(key)
            if last is not None and now - last < READ_DEDUPE_S:
                return
            self._reads[key] = now
        self.log("read", argv=argv, **fields)
