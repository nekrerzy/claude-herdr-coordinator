"""The demo's sample workspace derives the numbers the design shows: seven requests across four projects, and
payments-api with one approval, one running worker, two ready for review (PASS and FAIL) and one validated."""

from __future__ import annotations

import pytest
from demo_world import make_demo_world
from fakes import FakeHerdr

from coord_web.app import App, Config


@pytest.fixture
def demo(tmp_path, monkeypatch):
    for k in ("COORD_ROLE", "COORD_TASK", "COORD_HOME", "HERDR_WORKSPACE_ID"):
        monkeypatch.delenv(k, raising=False)
    w = make_demo_world(tmp_path, monkeypatch.setenv)
    herdr = FakeHerdr()
    herdr.panes, herdr.screens = w["panes"], w["screens"]
    cfg = Config(
        root=w["root"], socket=herdr.address, claude_projects=w["claude"], coord_bin=str(w["bindir"] / "coord")
    )
    yield App(cfg)
    herdr.close()


def test_workspace_counts(demo):
    o = {p["name"]: p for p in demo.overview()["projects"]}
    assert sum(p["needs"] for p in o.values()) == 7
    assert {n for n, p in o.items() if p["needs"]} == {"billing-jobs", "data-platform", "payments-api", "reporting"}
    assert [(o[n]["needs"], o[n]["running"], o[n]["ready"]) for n in ("payments-api", "reporting", "web-portal")] == [
        (1, 1, 2),
        (3, 0, 0),
        (0, 2, 0),
    ]
    assert o["audit-log"]["coordinator"] == "not running" and o["payments-api"]["coordinator"] == "idle"


def test_payments_api_view(demo):
    v = demo.project_view("payments-api")
    workers = {w["task"]: w for w in v["workers"]}
    assert set(workers) == {"schema-check", "ledger-export", "reconcile", "event-index", "audit-retention"}
    assert workers["ledger-export"]["review"] == "FAIL" and workers["event-index"]["review"] == "PASS"
    assert workers["schema-check"]["live"] == "blocked" and v["needs"]["dialogs"][0]["task"] == "schema-check"
    assert workers["audit-retention"]["state"] == "validated" and workers["audit-retention"]["headline"]
    assert [s["name"] for s in v["streams"]] and all(s["decision"] for s in v["streams"])
    assert v["events"][0]["task"] == "schema-check" and all(e["kind"] != "observe" for e in v["events"])
    assert v["coordinator"]["model"] == "claude-opus-5-5"
    assert "+WHERE sequence > :cursor" in demo.task_text("payments-api", "ledger-export", "diff")
    assert "Approve" not in demo.dialog("w5:p1")["lines"] and demo.dialog("w5:p1")["options"][0]["n"] == 1
