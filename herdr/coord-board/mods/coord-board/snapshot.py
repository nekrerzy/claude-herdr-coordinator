#!/usr/bin/env python3
"""Read-only snapshot of coord for the coord-board Herdr mod.

Prints one JSON object: every card with its board column, plus header counts. It runs
`coord status --json --no-sync` (live state, verified model/effort, context use) and
`coord todo list --json` (open hand-offs), and reads `registry.json` and each task's
`status.json` in $COORD_HOME. It never writes anything and never runs a mutating coord command.

Columns (from coord's TASK_STATES and live worker states; see RECIPE.md):
  needs    state blocked or failed, worker live at a dialog (live == blocked), or open todos on a task
           that is not ready_for_review (running, validated, cancelled)
  working  state running (live working; or stopped/gone without a final report: marked)
  ready    state ready_for_review (its open todos show on the card), or validated with the worker
           not yet closed
  done     validated (worker closed) or cancelled, changed in the last 24 h
Planned tasks without todos are not shown. Stream-level todos (no task) become one card per stream.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

DONE_WINDOW = 24 * 3600
GONE = ("exited", "gone", "replaced")
NEEDS_ORDER = {"dialog": 0, "blocked": 1, "failed": 2, "todo": 3}


def ts_of(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except (TypeError, ValueError):
        return None


def short_model(m: str | None) -> str:
    return (m or "-").removeprefix("claude-")


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def run_json(argv: list[str], errors: list[str]):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=25)
    except (OSError, subprocess.TimeoutExpired) as e:
        errors.append(f"{' '.join(argv[1:3])}: {e}")
        return None
    if p.returncode != 0:
        last = (p.stderr.strip().splitlines() or [f"exit {p.returncode}"])[-1]
        errors.append(f"{' '.join(argv[1:3])}: {last.removeprefix('coord: ')[:200]}")
        return None
    try:
        return json.loads(p.stdout)
    except ValueError:
        errors.append(f"{' '.join(argv[1:3])}: not JSON")
        return None


def place(task: dict, report: dict, live: str, todos: list, now: float) -> tuple[str | None, str]:
    """(column, mark) for one task, or (None, "") when the board leaves it out."""
    state = task["state"]
    if (
        state not in ("validated", "cancelled")
        and report.get("state")
        and report.get("seq", 0) > task.get("synced_report_seq", 0)
    ):
        state = report["state"]  # an unsynced worker report wins, as coord's own board shows it
    if state == "blocked":
        return "needs", "dialog" if live == "blocked" else "blocked"
    if live == "blocked" and state in ("running", "ready_for_review"):
        return "needs", "dialog"
    if state == "failed":
        return "needs", "failed"
    if state == "ready_for_review":  # its todos are post-review steps (push, open a PR): shown on the card
        return "ready", ""
    if todos:
        return "needs", "todo"
    if state == "running":
        if live in GONE:
            return "working", "gone"
        if live in ("idle", "done"):
            return "working", "stopped"
        return "working", "" if live == "working" else "unknown"
    worker = task.get("worker") or {}
    if state == "validated" and worker and worker.get("status") != "closed":
        return "ready", "validated"
    if state in ("validated", "cancelled"):
        changed = ts_of(task.get("updated")) or 0
        return ("done", state) if now - changed <= DONE_WINDOW else (None, "")
    return None, ""  # planned


def snapshot(home: Path, coord: str, now: float | None = None, status_rows=None, todo_rows=None) -> dict:
    now = time.time() if now is None else now
    errors: list[str] = []
    reg = read_json(home / "registry.json", None)
    if reg is None:
        return {"error": f"cannot read {home / 'registry.json'}", "cards": [], "counts": {}, "read_at": now}
    if status_rows is None:
        status_rows = run_json([coord, "status", "--json", "--no-sync"], errors) or []
    if todo_rows is None:
        todo_rows = run_json([coord, "todo", "list", "--json"], errors) or []
    status = {r["task"]: r for r in status_rows}
    by_task: dict[str, list] = {}
    by_stream: dict[str, list] = {}
    for t in todo_rows:
        item = {
            "id": t["id"],
            "text": t.get("text", ""),
            "cmd": t.get("cmd"),
            "where": t.get("where"),
            "ts": t.get("ts"),
        }
        if t.get("task"):
            by_task.setdefault(t["task"], []).append(item)
        else:
            by_stream.setdefault(t.get("stream") or "-", []).append(item)

    tasks = reg.get("tasks", {})
    cards = []
    for tid, task in tasks.items():
        report = read_json(home / "tasks" / tid / "status.json", {}) or {}
        row = status.get(tid, {})
        live = row.get("live") or "unknown"
        todos = by_task.get(tid, [])
        column, mark = place(task, report, live, todos, now)
        if not column:
            continue
        worker = task.get("worker") or {}
        changes = [x for x in (ts_of(task.get("updated")), ts_of(report.get("ts"))) if x]
        changes += [x for x in (ts_of(t.get("ts")) for t in todos) if x]
        since = max(changes) if changes else None
        esc = None
        for e in reversed(task.get("escalations") or []):
            child = e.get("child") if isinstance(e, dict) else None
            if child and child in tasks:
                esc = {"child": child, "state": tasks[child]["state"]}
                break
        result = home / "tasks" / tid / "result.md"
        headline = report.get("headline") or row.get("headline")
        cards.append(
            {
                "key": tid,
                "kind": "task",
                "column": column,
                "mark": mark,
                "state": task["state"],
                "report": report.get("state"),
                "live": live,
                "stream": task.get("stream") or "-",
                "repos": ",".join(
                    r["repo"] + ("" if r.get("mode") == "edit" else "(ro)") for r in task.get("repos", [])
                ),
                "model": row.get("model") or short_model(task.get("model")),
                "effort": row.get("effort") or task.get("effort") or "-",
                "ctx": row.get("ctx") if row.get("ctx") not in (None, "-") else None,
                "title": (task.get("title") or tid).splitlines()[0][:200],
                "headline": headline if headline and headline != "-" else None,
                "needs_user": report.get("needs_user") or [],
                "todos": todos,
                "links": [str(x) for x in report.get("links") or []],
                "result": str(result) if result.exists() else None,
                "worker": worker.get("agent_name"),
                "pane": worker.get("pane_id"),
                "worker_status": worker.get("status"),
                "escalation": esc,
                "escalation_of": task.get("escalation_of"),
                "since": since,
            }
        )
    for name, todos in by_stream.items():
        times = [x for x in (ts_of(t.get("ts")) for t in todos) if x]
        cards.append(
            {
                "key": f"stream:{name}",
                "kind": "stream",
                "column": "needs",
                "mark": "todo",
                "state": None,
                "live": None,
                "stream": name,
                "repos": "",
                "model": None,
                "effort": None,
                "ctx": None,
                "title": f"{len(todos)} hand-off{'s' if len(todos) != 1 else ''} for stream {name}",
                "headline": None,
                "needs_user": [],
                "todos": todos,
                "links": [],
                "result": None,
                "worker": None,
                "pane": None,
                "escalation": None,
                "escalation_of": None,
                "since": max(times) if times else None,
            }
        )

    def order(c):
        if c["column"] == "needs":  # most urgent kind first, then the one waiting longest
            return (NEEDS_ORDER.get(c["mark"], 9), c["since"] or 0)
        return (0, -(c["since"] or 0))  # newest first

    cards.sort(key=order)
    day0 = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    week = [0] * 7
    for task in tasks.values():
        for h in task.get("history") or []:
            if h.get("state") == "validated" and (t := ts_of(h.get("ts"))) is not None:
                ago = int((day0 - t) // 86400) + 1 if t < day0 else 0
                if 0 <= ago < 7:
                    week[6 - ago] += 1
    n = {k: sum(1 for c in cards if c["column"] == k) for k in ("needs", "working", "ready", "done")}
    return {
        "read_at": now,
        "error": "; ".join(errors) or None,
        "cards": cards,
        "counts": {
            **n,
            "tasks": sum(1 for c in cards if c["kind"] == "task"),
            "todos": len(todo_rows),
            "live": sum(1 for r in status_rows if r.get("live") in ("working", "idle", "done", "blocked")),
        },
        "validated_week": week,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--coord", default="coord")
    ap.add_argument("--home", default=os.environ.get("COORD_HOME") or str(Path("~/.local/share/coord").expanduser()))
    a = ap.parse_args()
    try:
        out = snapshot(Path(a.home).expanduser(), a.coord)
    except Exception as e:  # the board shows the error instead of going blank
        out = {"error": f"snapshot: {type(e).__name__}: {e}", "cards": [], "counts": {}, "read_at": time.time()}
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
