"""Tests for the coord-board snapshot: which coord task lands in which board column."""

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

sys.dont_write_bytecode = True  # keep __pycache__ out of the mod folder
SRC = Path(__file__).resolve().parents[1] / "mods" / "coord-board" / "snapshot.py"
spec = importlib.util.spec_from_file_location("coord_board_snapshot", SRC)
snap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap)

NOW = time.time()


def iso(ago: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(NOW - ago))


def task(tid, state, worker_status="prompted", updated=60, seq=0, **kw):
    return {
        "id": tid,
        "title": f"title of {tid}",
        "stream": "s1",
        "state": state,
        "updated": iso(updated),
        "repos": [{"repo": "r", "mode": "edit"}, {"repo": "q", "mode": "read"}],
        "worker": {"agent_name": f"w-{tid}", "pane_id": "wP:p1", "status": worker_status} if worker_status else None,
        "synced_report_seq": seq,
        "model": "claude-opus-5-5",
        "effort": "high",
        "history": [],
        "escalations": [],
        **kw,
    }


@pytest.mark.parametrize(
    ("state", "live", "todos", "report", "want"),
    [
        ("running", "working", [], {}, ("working", "")),
        ("running", "blocked", [], {}, ("needs", "dialog")),
        ("running", "idle", [], {}, ("working", "stopped")),
        ("running", "gone", [], {}, ("working", "gone")),
        ("running", "working", [{"id": 1}], {}, ("needs", "todo")),
        ("blocked", "idle", [], {}, ("needs", "blocked")),
        ("failed", "unknown", [], {}, ("needs", "failed")),
        ("ready_for_review", "exited", [{"id": 1}], {}, ("ready", "")),
        ("ready_for_review", "blocked", [], {}, ("needs", "dialog")),
        ("validated", "unknown", [{"id": 1}], {}, ("needs", "todo")),
        ("planned", "none", [], {}, (None, "")),
        # an unsynced worker report wins over the registry state
        ("running", "idle", [], {"state": "ready_for_review", "seq": 3}, ("ready", "")),
        ("running", "idle", [], {"state": "blocked", "seq": 3}, ("needs", "blocked")),
    ],
)
def test_place(state, live, todos, report, want):
    assert snap.place(task("t", state), report, live, todos, NOW) == want


def test_validated_open_worker_is_ready_and_closed_recent_is_done_old_is_hidden():
    assert snap.place(task("t", "validated"), {}, "unknown", [], NOW) == ("ready", "validated")
    assert snap.place(task("t", "validated", "closed"), {}, "unknown", [], NOW) == ("done", "validated")
    assert snap.place(task("t", "validated", "closed", updated=2 * 86400), {}, "unknown", [], NOW) == (None, "")
    assert snap.place(task("t", "cancelled", None), {}, "unknown", [], NOW) == ("done", "cancelled")


def test_snapshot_end_to_end(tmp_path):
    reg = {
        "tasks": {
            "a": task("a", "running"),
            "b": task("b", "ready_for_review"),
            "c": task("c", "validated", "closed", history=[{"ts": iso(10), "state": "validated"}]),
            "d": task("d", "planned", None),
        }
    }
    (tmp_path / "registry.json").write_text(json.dumps(reg))
    (tmp_path / "tasks" / "b").mkdir(parents=True)
    (tmp_path / "tasks" / "b" / "status.json").write_text(
        json.dumps(
            {
                "state": "ready_for_review",
                "headline": "done b",
                "needs_user": ["push b"],
                "links": ["/x/r.md"],
                "seq": 0,
            }
        )
    )
    (tmp_path / "tasks" / "b" / "result.md").write_text("# b\n")
    status = [
        {
            "task": "a",
            "live": "working",
            "model": "opus-5-5 ✓",
            "effort": "high ✓",
            "ctx": "10k/1M 1%",
            "headline": "-",
        },
        {"task": "b", "live": "exited", "model": "opus-5-5 ✓", "effort": "high ✓", "ctx": "-", "headline": "done b"},
    ]
    todos = [
        {"id": 7, "task": "b", "stream": "s1", "text": "push b", "cmd": "git push", "ts": iso(5)},
        {"id": 8, "task": None, "stream": "s2", "text": "decide", "cmd": None, "ts": iso(5)},
    ]
    out = snap.snapshot(tmp_path, "coord", now=NOW, status_rows=status, todo_rows=todos)
    cols = {c["key"]: c["column"] for c in out["cards"]}
    assert cols == {"a": "working", "b": "ready", "c": "done", "stream:s2": "needs"}
    b = next(c for c in out["cards"] if c["key"] == "b")
    assert (
        b["headline"] == "done b" and b["todos"][0]["cmd"] == "git push" and b["result"].endswith("tasks/b/result.md")
    )
    assert b["repos"] == "r,q(ro)" and b["ctx"] is None
    a = next(c for c in out["cards"] if c["key"] == "a")
    assert a["model"] == "opus-5-5 ✓" and a["headline"] is None and a["ctx"] == "10k/1M 1%"
    assert out["counts"] == {"needs": 1, "working": 1, "ready": 1, "done": 1, "tasks": 3, "todos": 2, "live": 1}
    assert out["validated_week"][6] == 1
    assert out["error"] is None


def test_missing_registry_reports_an_error(tmp_path):
    out = snap.snapshot(tmp_path, "coord", now=NOW, status_rows=[], todo_rows=[])
    assert "registry.json" in out["error"] and out["cards"] == []


def test_coord_failure_is_reported_not_raised(tmp_path):
    (tmp_path / "registry.json").write_text(json.dumps({"tasks": {"a": task("a", "running")}}))
    out = snap.snapshot(tmp_path, "/nonexistent/coord", now=NOW)
    assert out["error"] and "status" in out["error"]
    assert [c["column"] for c in out["cards"]] == ["working"]
