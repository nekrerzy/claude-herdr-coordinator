"""The coord command lines and Herdr calls each action makes, and the state the views read."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime

import pytest

from coord_web.app import Refused
from coord_web.herdr import observe_chunks, parse_dialog, split_input

CLEAN_ENV = {"COORD_ROLE": None, "COORD_TASK": None, "COORD_HOME": None}


def only(calls, key="argv"):
    return [c[key] for c in calls if key in c]


# ------------------------------------------------------------------ coord CLI
def test_todo_done_runs_coord_as_the_project_without_worker_env(app, world):
    assert app.todo_done("alpha", 1)["ok"]
    (call,) = world.calls()
    assert call["argv"] == ["todo", "done", "1"]
    assert call["env"] == {**CLEAN_ENV, "COORD_PROJECT": "alpha", "COORD_ROOT": str(world.root)}


def test_failed_coord_command_is_refused_with_its_message(app):
    with pytest.raises(Refused, match="no open todo #99"):
        app.todo_done("alpha", 99)


def test_ask_runs_coord_ask_from_the_project_in_view(app, world):
    app.ask("beta", "alpha", "Please bump the lockfile")
    (call,) = world.calls()
    assert call["argv"] == ["ask", "alpha", "Please bump the lockfile"] and call["env"]["COORD_PROJECT"] == "beta"
    with pytest.raises(Refused):
        app.ask("alpha", "alpha", "x")  # the writer itself never asks
    with pytest.raises(KeyError):
        app.ask("alpha", "nope", "x")


def test_repo_register_command_line(app, world):
    app.repo_register("alpha", "new-repo", str(world.repo_dir), "monorepo", ["a/uv.lock", " "])
    (call,) = world.calls()
    assert call["argv"] == [
        "repo",
        "add",
        "new-repo",
        str(world.repo_dir),
        "--kind",
        "monorepo",
        "--shared",
        "a/uv.lock",
    ]
    assert call["env"]["COORD_PROJECT"] == "alpha"
    for bad in [
        ("Bad Name", str(world.repo_dir), "repo", []),
        ("x", "relative/path", "repo", []),
        ("x", str(world.repo_dir), "weird", []),
        ("x", str(world.repo_dir), "repo", ["--evil"]),
    ]:
        with pytest.raises(Refused):
            app.repo_register("alpha", *bad)


def test_stream_show_and_status_are_read_only_commands(app, world):
    assert "## Next" in app.stream_show("alpha", "web")
    app.status_rows("alpha")
    argvs = only(world.calls())
    assert argvs == [["stream", "show", "web"], ["status", "--json", "--no-sync"]]
    with pytest.raises(Refused):
        app.stream_show("alpha", "../x")


def test_start_coordinator_resumes_the_recorded_session(app, world, herdr):
    herdr.panes.pop("w1:p1")  # the coordinator pane is gone
    out = app.start_coordinator("alpha")
    assert "started" in out["out"]
    assert only(world.calls(), "coordinator") == [
        ["--project", "alpha", "--resume", "11111111-2222-3333-4444-555555555555"]
    ]


def test_start_coordinator_refused_while_it_runs(app):
    with pytest.raises(Refused, match="running"):
        app.start_coordinator("alpha")


def test_start_refused_from_the_projects_own_workspace(app, herdr, monkeypatch):
    herdr.panes.pop("w1:p1")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")  # labelled alpha in the fake
    with pytest.raises(Refused, match="workspace"):
        app.start_coordinator("alpha")


# ------------------------------------------------------------------ chat input
def test_send_chat_types_text_then_enter_into_the_coordinator(app, herdr, world):
    app.send_chat("alpha", "  Go with A\nand B  ")
    assert [(c["method"], c["params"]) for c in herdr.sent()] == [
        ("pane.send_input", {"pane_id": "w1:p1", "text": "Go with A\nand B"}),
        ("pane.send_input", {"pane_id": "w1:p1", "keys": ["enter"]}),
    ]
    rec = [r for r in world.audit() if r["action"] == "input"][0]
    assert rec["kind"] == "chat" and rec["text"] == "Go with A\nand B" and rec["role"] == "coordinator"


@pytest.mark.parametrize("status,match", [("blocked", "dialog"), (None, "not running")])
def test_send_chat_refused_at_a_dialog_or_without_a_coordinator(app, herdr, status, match):
    herdr.panes["w1:p1"]["agent_status"] = status
    if status is None:
        herdr.panes["w1:p1"]["agent"] = None
    with pytest.raises(Refused, match=match):
        app.send_chat("alpha", "hello")
    assert herdr.sent() == []


def test_send_chat_validates_text(app):
    for bad in ["", "   ", "x" * 9000]:
        with pytest.raises(Refused):
            app.send_chat("alpha", bad)


# ------------------------------------------------------------------ dialogs
def test_dialog_and_answer_navigate_with_arrows(app, herdr):
    d = app.dialog("w1:p3")
    assert [o["n"] for o in d["options"]] == [1, 2, 3] and d["selected"] == 1
    assert d["role"]["task"] == "t-dialog"
    out = app.answer("w1:p3", 3)
    assert out["keys"] == ["down", "down", "enter"] and out["label"].startswith("No")
    assert herdr.sent()[-1]["params"] == {"pane_id": "w1:p3", "keys": ["down", "down", "enter"]}
    with pytest.raises(Refused):
        app.answer("w1:p3", 7)


def test_parse_dialog_follows_the_selection_marker():
    d = parse_dialog("Do it?\n  1. Yes\n❯ 2. No\n")
    assert d["selected"] == 2
    assert parse_dialog("just text\n")["options"] == []


def test_split_input_orders_text_and_keys():
    assert split_input("ab\rc\x1b[Bd\x7f") == [
        {"text": "ab"},
        {"keys": ["enter"]},
        {"text": "c"},
        {"keys": ["down"]},
        {"text": "d"},
        {"keys": ["backspace"]},
    ]


def test_observe_output_is_unwrapped(tmp_path):
    script = tmp_path / "obs.py"
    script.write_text(
        "import base64, json\n"
        "print(json.dumps({'bytes': base64.b64encode(b'\\x1b[31mhi').decode()}))\n"
        "print('raw line')\n"
        "print(json.dumps({'other': 1}))\n"
    )
    proc = subprocess.Popen(["python3", str(script)], stdout=subprocess.PIPE)
    assert list(observe_chunks(proc)) == [b"\x1b[31mhi", b"raw line\n"]
    proc.wait()


# ------------------------------------------------------------------ views
def test_needs_follow_the_board_rules(app):
    n = app.store.needs("alpha", app.panes())
    assert [d["task"] for d in n["dialogs"]] == ["t-dialog"]
    assert [b["task"] for b in n["blocked"]] == ["t-blocked"] and n["blocked"][0]["headline"] == "Which DB?"
    assert [f["task"] for f in n["failed"]] == ["t-fail"]
    assert [t["id"] for t in n["todos"]] == [1]  # #2 is done
    assert n["count"] == 4


def test_coordinator_dialog_counts_and_offline_herdr(app, herdr):
    herdr.panes["w1:p1"]["agent_status"] = "blocked"
    n = app.store.needs("alpha", app.panes(max_age=0))
    assert n["dialogs"][0]["role"] == "coordinator"
    offline = app.store.needs("alpha", None)
    assert offline["dialogs"] == [] and offline["count"] == 3


def test_overview_lists_projects_with_badges(app):
    o = app.overview()
    assert [(p["name"], p["needs"], p["coordinator"]) for p in o["projects"]] == [
        ("alpha", 4, "idle"),
        ("beta", 0, "not running"),
    ]
    assert o["herdr"]["ok"]


def test_project_view(app, world):
    v = app.project_view("alpha")
    assert v["writes"] == ["ai-pro"] and v["description"] == "A"
    assert v["coordinator"]["model"] == "claude-opus-5-5" and v["coordinator"]["context_pct"] == 18
    assert v["coordinator"]["status"] == "idle"
    workers = {w["task"]: w for w in v["workers"]}
    assert set(workers) == {"t-run", "t-dialog"}  # t-done: validated, worker closed, not changed in the last hour
    assert workers["t-run"]["review"] == "PASS" and workers["t-run"]["has_result"] and workers["t-run"]["has_diff"]
    assert workers["t-run"]["pane"] == "w1:p2"
    reg_path = world.root / "projects" / "alpha" / "registry.json"
    reg = json.loads(reg_path.read_text())
    reg["tasks"]["t-done"]["updated"] = datetime.now().astimezone().isoformat()
    reg_path.write_text(json.dumps(reg))
    done = {w["task"]: w for w in app.workers("alpha", app.panes())}["t-done"]
    assert done["state"] == "validated" and done["pane"] is None and done["headline"] == "Built it"
    assert done["model"] == "opus-5-5" and done["ctx"] is None
    assert v["streams"][0]["name"] == "web" and v["streams"][0]["next"] == "Build v1"
    assert v["streams"][0]["state"] == "Spike validated"


def test_unknown_project_and_task(app):
    with pytest.raises(KeyError):
        app.project_view("../beta")
    with pytest.raises(Refused):
        app.task_text("alpha", "nope", "result")


def test_pane_roles_are_the_input_allowlist(app):
    roles = app.store.pane_roles()
    assert roles["w1:p1"] == {"project": "alpha", "role": "coordinator", "task": None}
    assert set(roles) == {"w1:p1", "w1:p2", "w1:p3", "w1:p4"}  # not the closed worker w1:p5


def test_repos_view(app):
    rows = {r["name"]: r for r in app.repos()["repos"]}
    assert rows["ai-pro"]["writer"] == "alpha" and rows["ai-pro"]["shared_paths"] == ["uv.lock"]
    assert rows["ai-pro"]["in_use"][0]["task"] == "t-run"
    assert rows["other"]["writer"] == "beta" and rows["other"]["kind"] == "monorepo"


def test_diff_runs_git_against_the_base(app, world, monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, "+added\n", "")

    monkeypatch.setattr("coord_web.app.subprocess.run", fake_run)
    out = app.task_text("alpha", "t-run", "diff")
    assert seen["argv"] == ["git", "-C", str(world.repo_dir), "diff", "abc1234"] and "+added" in out


# ------------------------------------------------------------------ new project
def plan_body(world, **kw):
    body = {
        "mode": "new",
        "path": str(world.tmp / "repos" / "indy"),
        "name": "indy",
        "description": "Indie game",
        "what": "A small browser game",
        "prod": "Nothing yet",
        "push": "Me",
        "start": True,
        "from": "alpha",
    }
    body.update(kw)
    return body


def test_plan_shows_the_exact_commands(app, world):
    p = app.plan_project(plan_body(world))
    assert p["ok"], p["errors"]
    path = str(world.tmp / "repos" / "indy")
    assert [s["display"] for s in p["steps"]] == [
        f"git init -b main {path}",
        f"COORD_PROJECT=alpha coord repo add indy {path}",
        "COORD_PROJECT=alpha coord project add indy --write indy --description 'Indie game'",
        f"write the Project facts into {world.tmp}/start/indy/CLAUDE.md",
        "coord-coordinator --project indy",
    ]
    assert p["checks"][-1]["text"].startswith("Free")
    assert world.calls() == []  # planning runs nothing


@pytest.mark.parametrize(
    "kw,error",
    [
        ({"name": "alpha"}, "already exists"),
        ({"name": "Bad"}, "Name"),
        ({"path": "relative"}, "absolute"),
        ({"mode": "existing", "path": "/"}, None),  # / is no git repo (checked below)
        ({"repo": "ai-pro"}, "registered for"),
    ],
)
def test_plan_errors(app, world, kw, error):
    p = app.plan_project(plan_body(world, **kw))
    assert not p["ok"]
    if error:
        assert any(error in e for e in p["errors"]), p["errors"]


def test_plan_existing_registered_repo_written_by_another_project(app, world):
    subprocess.run(["git", "init", "-q", str(world.repo_dir)], check=True)
    p = app.plan_project(plan_body(world, mode="existing", path=str(world.repo_dir)))
    assert not p["ok"] and any("written by project alpha" in e for e in p["errors"])
    assert p["checks"][0]["text"] == "Already registered as repo ai-pro."


def test_create_runs_each_step_and_fills_the_facts(app, world):
    out = app.create_project(plan_body(world))
    assert out["ok"], out
    path = world.tmp / "repos" / "indy"
    assert (path / ".git").is_dir()
    calls = world.calls()
    assert only(calls) == [
        ["repo", "add", "indy", str(path)],
        ["project", "add", "indy", "--write", "indy", "--description", "Indie game"],
    ]
    assert all(c["env"]["COORD_PROJECT"] == "alpha" for c in calls if "argv" in c)
    assert only(calls, "coordinator") == [["--project", "indy"]]
    md = (world.tmp / "start" / "indy" / "CLAUDE.md").read_text()
    assert "- What the project is: A small browser game\n" in md
    assert "- Environments, and which of them count as production: Nothing yet\n" in md
    assert "- Who pushes, merges and deploys: Me\n" in md and "- Repos it writes: x\n" in md
    actions = [r["action"] for r in world.audit()]
    assert actions.count("run") == 4 and "write" in actions  # git init, repo add, project add, coord-coordinator


def test_create_stops_at_the_first_failure(app, world):
    body = plan_body(world, start=False)
    (world.bindir / "coord").write_text("#!/bin/sh\necho 'coord: repo add failed' >&2\nexit 1\n")
    out = app.create_project(body)
    assert not out["ok"]
    assert [s["ok"] for s in out["steps"]] == [True, False]
    assert "repo add failed" in out["steps"][1]["out"]


def test_create_refuses_an_invalid_plan(app, world):
    with pytest.raises(Refused):
        app.create_project(plan_body(world, name="alpha"))


def test_facts_never_overwrite_filled_lines(app, world):
    app.create_project(plan_body(world, start=False))
    md = world.tmp / "start" / "indy" / "CLAUDE.md"
    md.write_text(md.read_text().replace("Nothing yet", "AWS prod"))
    app.write_facts("indy", {"what": "changed", "prod": "x", "push": ""})
    text = md.read_text()
    assert "AWS prod" in text and "changed" not in text  # filled lines are the user's


def test_status_rows_tolerate_bad_json(app, world):
    (world.bindir / "coord").write_text("#!/bin/sh\necho not-json\n")
    assert app.status_rows("alpha") == []


def test_read_json_files_are_never_written(app, world):
    before = {p: p.read_bytes() for p in world.root.rglob("*.json")}
    app.overview()
    app.project_view("alpha")
    app.repos()
    after = {p: p.read_bytes() for p in world.root.rglob("*.json")}
    assert before == after
    assert (
        json.loads((world.root / "projects" / "alpha" / "registry.json").read_text())["coordinator"]["pane_id"]
        == "w1:p1"
    )


# ------------------------------------------------------------------ review fixes
@pytest.mark.parametrize("frm", [None, "", "nope"])
def test_repo_register_without_a_project_runs_as_the_first_project(app, world, frm):
    """Without COORD_PROJECT, coord repo add writes the legacy root registry and the repo never shows."""
    app.repo_register(frm, "new-repo", str(world.repo_dir), "repo", [])
    (call,) = world.calls()
    assert call["argv"][:2] == ["repo", "add"] and call["env"]["COORD_PROJECT"] == "alpha"


def test_coordinator_start_gets_the_ui_root(app, world, herdr):
    """With --root, coord-coordinator must see the same COORD_ROOT, or it reports an unknown project."""
    herdr.panes.pop("w1:p1")
    app.start_coordinator("alpha")
    (call,) = [c for c in world.calls() if "coordinator" in c]
    assert call["coordinator_env"] == {**CLEAN_ENV, "COORD_PROJECT": None, "COORD_ROOT": str(world.root)}


def test_wizard_start_step_gets_the_ui_root(app, world):
    app.create_project(plan_body(world))
    (call,) = [c for c in world.calls() if "coordinator" in c]
    assert call["coordinator"] == ["--project", "indy"] and call["coordinator_env"]["COORD_ROOT"] == str(world.root)


def test_observe_chunks_yield_empty_when_idle(tmp_path):
    script = tmp_path / "quiet.py"
    script.write_text("import time\ntime.sleep(5)\n")
    proc = subprocess.Popen(["python3", str(script)], stdout=subprocess.PIPE)
    try:
        assert next(observe_chunks(proc, idle=0.1)) == b""
    finally:
        proc.kill()
        proc.wait()
