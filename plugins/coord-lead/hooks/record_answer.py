#!/usr/bin/env python3
"""Stop hook: append the lead's end-of-turn message to $COORD_HOME/streams/$COORD_STREAM/answers.jsonl.

One JSON line {ts, session_id, text} per turn, under a lock; text capped at 200 KB. Stdlib only.
It never fails the turn: every error is swallowed and the exit code is always 0.
"""

import fcntl
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

TEXT_MAX = 200 * 1024  # bytes of UTF-8
STREAM_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")  # same rule as bin/coord


def record(raw: str) -> None:
    stream = os.environ.get("COORD_STREAM", "")
    if not STREAM_RE.match(stream):
        return
    home = Path(os.environ.get("COORD_HOME", "~/.local/share/coord")).expanduser()
    d = home / "streams" / stream
    if not (d / "stream.json").is_file():
        return  # never create stream directories
    event = json.loads(raw)
    text = event.get("last_assistant_message") if isinstance(event, dict) else None
    if not isinstance(text, str):
        return
    data = text.encode("utf-8", "surrogatepass")
    entry = {
        "ts": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
        "session_id": event.get("session_id"),
        "text": data[:TEXT_MAX].decode("utf-8", "ignore") if len(data) > TEXT_MAX else text,
    }
    if len(data) > TEXT_MAX:
        entry["truncated"] = True
    line = json.dumps(entry) + "\n"
    with open(d / "answers.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(d / "answers.jsonl", "a") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def main() -> int:
    try:
        record(sys.stdin.read())
    except BaseException:  # noqa: BLE001 - a hook must never fail the lead's turn
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
