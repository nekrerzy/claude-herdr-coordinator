"""Tests for bin/coord using a fake herdr binary (no model calls, no live Herdr)."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

FAKE_HERDR = r"""#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_HERDR_STATE"]))
args = sys.argv[1:]
with open(os.environ["FAKE_HERDR_STATE"] + ".calls", "a") as log:
    log.write(json.dumps(args) + "\n")
def err(code):
    print(json.dumps({"error": {"code": code, "message": code}}), file=sys.stderr); sys.exit(1)
if args[:2] == ["tab", "create"]:
    n = sum(1 for _ in open(os.environ["FAKE_HERDR_STATE"] + ".calls"))
    state["panes"].append(f"w1:p{n}")
    if state.get("new_pane_agent"):  # an agent appears in the new pane (status given)
        sess = {"value": "s-new"}
        state["agents"].append(
            {"pane_id": f"w1:p{n}", "agent": "claude", "agent_status": state["new_pane_agent"], "agent_session": sess}
        )
    json.dump(state, open(os.environ["FAKE_HERDR_STATE"], "w"))
    print(json.dumps({"result": {"tab": {"tab_id": f"w1:t{n}"}, "root_pane": {"pane_id": f"w1:p{n}"}}}))
elif args[:2] == ["tab", "list"]:
    print(json.dumps({"result": {"tabs": state.get("tabs", [])}}))
elif args[:2] == ["pane", "read"]:
    print(state.get("screen", ""))
elif args[:2] == ["agent", "start"] and state.get("start_error"):
    err(state["start_error"])
elif args[:2] in (["agent", "start"], ["agent", "prompt"], ["tab", "close"], ["agent", "send-keys"], ["pane", "run"]):
    print(json.dumps({"result": {}}))
elif args[:2] == ["agent", "list"]:
    print(json.dumps({"result": {"agents": state["agents"]}}))
elif args[:2] == ["pane", "get"]:
    if args[2] in state["panes"]:
        print(json.dumps({"result": {"pane": {"pane_id": args[2]}}}))
    else:
        err("pane_not_found")
elif args == ["--version"]:
    print("herdr 0.9.1")
elif args[:2] == ["notification", "show"]:
    print(json.dumps({"result": {"shown": False}}))
elif args[:2] == ["workspace", "list"]:
    print(json.dumps({"result": {"workspaces": state.get("workspaces", [])}}))
elif args[:2] == ["workspace", "create"]:
    n = sum(1 for _ in open(os.environ["FAKE_HERDR_STATE"] + ".calls"))
    ws = {"workspace_id": f"w{n}", "label": args[args.index("--label") + 1] if "--label" in args else None}
    res = {"workspace": ws, "tab": {"tab_id": f"w{n}:t1"}, "root_pane": {"pane_id": f"w{n}:p1"}}
    print(json.dumps({"result": res}))
elif args[:2] == ["workspace", "focus"]:
    print(json.dumps({"result": {}}))
else:
    err("unsupported_in_fake")
"""


def load_coord():
    loader = importlib.machinery.SourceFileLoader("coord_mod", str(ROOT / "bin" / "coord"))
    spec = importlib.util.spec_from_loader("coord_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def coord(tmp_path, monkeypatch):
    mod = load_coord()
    home = tmp_path / "home"
    fake = tmp_path / "herdr"
    fake.write_text(FAKE_HERDR)
    fake.chmod(0o755)
    state = tmp_path / "herdr-state.json"
    monkeypatch.setattr(mod, "HOME", home)
    monkeypatch.setattr(mod, "HERDR", str(fake))
    monkeypatch.setattr(mod, "CLAUDE_PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(mod, "CLAUDE_JSON", tmp_path / "claude.json")
    monkeypatch.setenv("FAKE_HERDR_STATE", str(state))
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.delenv("COORD_ROLE", raising=False)
    mod.cmd_init(None)
    atomic = mod.atomic_write
    atomic(
        home / "policy.json",
        json.dumps(
            {
                "watch": {"poll_seconds": 1, "idle_confirm_seconds": 0, "toast": False},
                "worktree_root": str(tmp_path / "worktrees"),
            }
        ),
    )

    def set_herdr(agents, panes=None, **extra):
        panes = [a["pane_id"] for a in agents] if panes is None else panes
        state.write_text(json.dumps({"agents": agents, "panes": panes, **extra}))

    set_herdr([])
    mod.set_herdr = set_herdr
    mod.tmp = tmp_path
    return mod


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    (path / "a.txt").write_text("one\n")
    (path / "uv.lock").write_text("lock\n")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True
    )
    return path


def run(coord, *argv):
    assert coord.main(list(argv)) == 0


def add_running_task(coord, title="demo", pane="w1:p9", session="s-1"):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / f"repo-{title}")))
    run(coord, "task", "add", "--title", title, "--repo", "r")
    with coord.registry_edit() as reg:
        tid = next(iter(t for t in reg["tasks"] if title in t))
        task = reg["tasks"][tid]
        task["worker"] = {
            "agent_name": "w001",
            "pane_id": pane,
            "session_id": session,
            "launched": "x",
            "status": "prompted",
            "prompted": "x",
            "model": task["model"],
            "effort": task["effort"],
        }
        coord.set_state(task, "running")
    return tid


def agent(pane, status, seq, session="s-1"):
    return {
        "pane_id": pane,
        "agent": "claude",
        "agent_status": status,
        "state_change_seq": seq,
        "agent_session": {"value": session},
    }


def inbox(coord):
    return coord.read_jsonl(coord.HOME / "inbox.jsonl")


def test_paths_overlap(coord):
    assert coord.paths_overlap(["packages/a"], ["packages/a/src"])
    assert not coord.paths_overlap(["packages/a"], ["packages/ab"])
    assert coord.paths_overlap([], ["x"])  # undeclared = whole repo


def test_resolve_model_rejects_unsupported(coord):
    policy = coord.load_policy()
    assert coord.resolve_model(policy, "complex", None, None)["model"] == "claude-opus-5-5"
    assert coord.resolve_model(policy, "exceptional", None, None) == {
        "tier": "exceptional",
        "model": "claude-fable-5-2",
        "effort": "high",
        "source": "tier:exceptional",
    }
    with pytest.raises(coord.CoordError):
        coord.resolve_model(policy, "routine", None, "ultra")
    with pytest.raises(coord.CoordError):
        coord.resolve_model(policy, "routine", "gpt-5", None)


def test_model_aliases_resolve_to_full_ids_and_errors_name_the_choices(coord):
    policy = coord.load_policy()
    for given, full in (
        ("opus-5-5", "claude-opus-5-5"),
        ("opus", "claude-opus-5-5"),
        ("fable", "claude-fable-5-2"),
        ("sonnet-5-5", "claude-sonnet-5-5"),
        ("claude-haiku-5-5", "claude-haiku-5-5"),
    ):
        assert coord.resolve_model(policy, "routine", given, None)["model"] == full
    with pytest.raises(coord.CoordError, match="aliases: opus, sonnet, fable, haiku"):
        coord.resolve_model(policy, "routine", "opus-9", None)
    with pytest.raises(
        coord.CoordError, match=r"complex \(claude-opus-5-5 / high\).*routine \(claude-sonnet-5-5 / medium\)"
    ):
        coord.resolve_model(policy, "standard", None, None)


def test_report_notifies_once_and_survives_watcher_restart(coord, monkeypatch):
    tid = add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "working", 1)])
    coord.Watcher().reconcile()
    assert inbox(coord) == []
    monkeypatch.setenv("COORD_TASK_ID", tid)
    run(coord, "report", "--state", "ready_for_review", "--summary", "done", "--headline", "done")
    coord.set_herdr([agent("w1:p9", "idle", 2)])
    coord.Watcher().reconcile()
    w2 = coord.Watcher()  # restart: state reloaded from disk
    w2.reconcile()
    w2.reconcile()
    kinds = [e["kind"] for e in inbox(coord)]
    assert kinds == ["ready_for_review"]  # no duplicate, no spurious idle_no_report


def test_idle_without_report_blocked_and_exit(coord):
    add_running_task(coord)
    w = coord.Watcher()
    coord.set_herdr([agent("w1:p9", "working", 1)])
    w.reconcile()
    coord.set_herdr([agent("w1:p9", "idle", 2)])
    w.reconcile()
    w.reconcile()  # idle confirmed on a later pass
    coord.set_herdr([agent("w1:p9", "blocked", 3)])
    w.reconcile()
    coord.set_herdr([], panes=[])  # pane closed
    w.reconcile()
    assert [e["kind"] for e in inbox(coord)] == ["idle_no_report", "blocked_dialog", "exited"]


def test_missed_completion_is_recovered_after_restart(coord):
    add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "working", 1)])
    coord.Watcher().reconcile()  # watcher saw it working, then stopped
    coord.set_herdr([agent("w1:p9", "done", 5)])  # finished while watcher was down
    w = coord.Watcher()
    w.reconcile()
    w.reconcile()
    assert [e["kind"] for e in inbox(coord)] == ["idle_no_report"]


def test_inbox_cursor(coord, capsys):
    add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "blocked", 1)])
    coord.Watcher().reconcile()
    run(coord, "inbox")
    assert "blocked_dialog" in capsys.readouterr().out
    run(coord, "inbox")
    assert "no unread" in capsys.readouterr().out


def notify(coord, kind, task="t001-demo"):
    w = coord.Watcher()
    w.notify(task, f"{kind}:{len(inbox(coord))}", kind, f"{kind} text")


def test_inbox_kinds_validated_at_cli(coord, capsys):
    with pytest.raises(SystemExit):
        coord.main(["inbox", "--kinds", "ready_for_review,bogus"])
    assert "unknown kind(s) ['bogus']" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        coord.main(["inbox", "--kinds", "failed", "--actionable"])
    assert coord.ACTIONABLE_KINDS == (
        "blocked",
        "ready_for_review",
        "failed",
        "blocked_dialog",
        "exited",
        "idle_no_report",
    )


def test_actionable_wait_skips_running_and_keeps_it_unread(coord, capsys, monkeypatch):
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    notify(coord, "running")
    capsys.readouterr()
    assert coord.main(["inbox", "--wait", "--actionable", "--timeout", "1", "--batch", "0"]) == 0
    assert "timeout" in capsys.readouterr().out  # a progress report does not wake
    notify(coord, "running")
    notify(coord, "ready_for_review")
    capsys.readouterr()
    run(coord, "inbox", "--wait", "--actionable", "--batch", "0")
    out = capsys.readouterr().out
    assert "ready_for_review" in out and "running text" not in out
    assert "+2 entries of other kinds marked read" in out  # older running entries are drained
    assert coord.unread_inbox() == [] and coord.inbox_cursor() == 3
    notify(coord, "running")  # newer than anything delivered: stays unread, does not wake
    notify(coord, "failed")
    notify(coord, "running")
    capsys.readouterr()
    run(coord, "inbox", "--wait", "--actionable", "--batch", "0")
    out = capsys.readouterr().out
    assert "failed text" in out and "+1 entries" in out
    assert [e["kind"] for e in coord.unread_inbox()] == ["running"]  # the one after the wake
    run(coord, "inbox", "--all")
    assert capsys.readouterr().out.count("running text") == 4  # history keeps every entry
    run(coord, "inbox")
    assert "running text" in capsys.readouterr().out and coord.unread_inbox() == []


def test_unknown_inbox_kind_fails_open(coord, capsys):
    coord.append_line(coord.HOME / "inbox.jsonl", {"id": 1, "ts": "2026-01-01T00:00:00", "task": "x", "kind": "new"})
    coord.append_line(
        coord.HOME / "inbox.jsonl", {"id": 2, "ts": "2026-01-01T00:00:00", "task": "x", "kind": "running", "text": ""}
    )
    run(coord, "inbox", "--wait", "--actionable", "--batch", "0")
    out = capsys.readouterr().out
    assert "new (unknown kind)" in out and "running" not in out.split("\n")[0]
    assert coord.inbox_cursor() == 1 and [e["id"] for e in coord.unread_inbox()] == [2]


def test_dry_run_pins_model_effort_and_disables_advisor(coord, capsys):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    run(coord, "task", "add", "--title", "hard question", "--repo", "r", "--tier", "exceptional")
    capsys.readouterr()
    run(coord, "launch", "t001", "--dry-run")
    plan = json.loads(capsys.readouterr().out)
    cmd = plan["command"]
    assert cmd[cmd.index("--model") + 1] == "claude-fable-5-2"
    assert cmd[cmd.index("--effort") + 1] == "high"
    assert plan["env"]["CLAUDE_CODE_EFFORT_LEVEL"] == "high"
    assert plan["env"]["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] == "1"
    assert not Path(plan["repos"][0]["worktree"]).exists()  # dry run has no side effects


def test_worktree_preserves_uncommitted_source_changes(coord):
    src = make_repo(coord.tmp / "repo")
    (src / "a.txt").write_text("user edit\n")
    (src / "notes.txt").write_text("untracked\n")
    run(coord, "repo", "add", "r", str(src))
    run(coord, "task", "add", "--title", "x", "--repo", "r")
    reg = coord.load_registry()
    plan = coord.plan_repos(reg, reg["tasks"]["t001-x"], coord.load_policy())
    coord.ensure_worktree(plan[0])
    coord.ensure_worktree(plan[0])  # idempotent
    wt = Path(plan[0]["worktree"])
    assert (wt / "a.txt").read_text() == "one\n"
    assert not (wt / "notes.txt").exists()
    assert (src / "a.txt").read_text() == "user edit\n" and (src / "notes.txt").exists()
    assert len(plan[0]["source_dirty"]) == 2


def test_overlap_detection_and_worker_guard(coord, monkeypatch):
    run(coord, "repo", "add", "m", str(make_repo(coord.tmp / "mono")), "--kind", "monorepo")
    assert coord.load_registry()["repos"]["m"]["shared_paths"] == ["uv.lock"]
    run(coord, "task", "add", "--title", "a", "--repo", "m", "--paths", "packages/a")
    run(coord, "task", "add", "--title", "b", "--repo", "m", "--paths", "packages/b")
    run(coord, "task", "add", "--title", "c", "--repo", "m", "--paths", "packages/a/sub")
    with coord.registry_edit() as reg:
        coord.set_state(reg["tasks"]["t001-a"], "running")
    reg = coord.load_registry()
    assert coord.check_conflicts(reg, reg["tasks"]["t002-b"], {}) == []
    assert coord.check_conflicts(reg, reg["tasks"]["t003-c"], {})
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["launch", "t002"]) == 1


def test_cli_runs_with_system_python():
    out = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "coord"), "--help"],
        capture_output=True,
        text=True,
        env={**os.environ, "COORD_HOME": "/nonexistent"},
    )
    assert out.returncode == 0 and "relaunch" in out.stdout


def test_idle_before_kickoff_is_not_a_completion(coord):
    add_running_task(coord)
    with coord.registry_edit() as reg:
        reg["tasks"]["t001-demo"]["worker"].pop("prompted", None)
    w = coord.Watcher()
    coord.set_herdr([agent("w1:p9", "blocked", 1)])  # e.g. trust dialog at startup
    w.reconcile()
    coord.set_herdr([agent("w1:p9", "idle", 2)])
    w.reconcile()
    w.reconcile()
    assert [e["kind"] for e in inbox(coord)] == ["blocked_dialog"]


def test_ids_cannot_escape_coord_home(coord):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    assert coord.main(["task", "add", "--title", "a", "--repo", "r", "--id", "../../escaped"]) == 1
    assert coord.main(["repo", "add", "../x", str(coord.tmp / "repo")]) == 1
    assert not (coord.HOME.parent.parent / "escaped").exists()


def test_worker_cannot_report_for_another_task(coord, monkeypatch):
    tid = add_running_task(coord)
    run(coord, "task", "add", "--title", "victim", "--repo", "r")
    monkeypatch.setenv("COORD_ROLE", "worker")
    monkeypatch.setenv("COORD_TASK_ID", tid)
    assert coord.main(["report", "--task", "t002-victim", "--state", "ready_for_review", "--summary", "x"]) == 1
    assert coord.read_report("t002-victim") is None
    run(coord, "report", "--state", "running", "--summary", "own task ok")


def test_watcher_ids_never_fall_below_inbox(coord):
    coord.append_line(coord.HOME / "inbox.jsonl", {"id": 7, "task": "x", "kind": "k", "text": "", "ts": "t"})
    coord.atomic_write(coord.HOME / "inbox.cursor", "7")
    add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "blocked", 1)])
    coord.Watcher().reconcile()  # no watcher-state.json existed
    assert [e["id"] for e in coord.unread_inbox()] == [8]


def test_worker_deny_list_in_launch_command(coord, capsys):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    run(coord, "task", "add", "--title", "x", "--repo", "r")
    capsys.readouterr()
    run(coord, "launch", "t001", "--dry-run")
    cmd = json.loads(capsys.readouterr().out)["command"]
    deny = cmd[cmd.index("--disallowedTools") + 1]
    assert "Bash(coord launch *)" in deny and "Bash(herdr *)" in deny and "registry.json" in deny
    plugins = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--plugin-dir"]
    assert plugins == [str(ROOT / "plugins" / "coord-ui"), str(ROOT / "plugins" / "coord-hooks")]


def test_coordinator_launcher_loads_mod_and_sets_role(tmp_path):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    (fakebin / "claude").write_text('#!/bin/sh\necho "role=$COORD_ROLE"\nprintf "%s\\n" "$@"\n')
    (fakebin / "claude").chmod(0o755)
    env = {**os.environ, "HERDR_ENV": "1", "PATH": f"{fakebin}:{os.environ['PATH']}"}
    out = subprocess.run(
        [str(ROOT / "bin" / "coord-coordinator"), "--continue"], capture_output=True, text=True, env=env
    )
    lines = out.stdout.splitlines()
    assert out.returncode == 0 and lines[0] == "role=coordinator"
    plugins = [lines[i + 1] for i, arg in enumerate(lines) if arg == "--plugin-dir"]
    assert plugins == [str(ROOT / "plugins" / "coord-ui"), str(ROOT / "plugins" / "coord-hooks")]
    assert lines[-1] == "--continue"


def make_fakebin(path: Path, claude="2.1.321 (Claude Code)", herdr="herdr 0.9.1", uv="uv 0.12.5") -> Path:
    path.mkdir()
    for name, version in (("claude", claude), ("herdr", herdr), ("uv", uv)):
        if version:
            (path / name).write_text(f"#!/bin/sh\necho '{version}'\n")
            (path / name).chmod(0o755)
    return path


def test_worktree_root_and_claude_dir_overrides(coord, monkeypatch, tmp_path):
    monkeypatch.delenv("COORD_WORKTREE_ROOT", raising=False)
    assert coord.worktree_root({"worktree_root": None}) == coord.HOME / "worktrees"
    assert coord.worktree_root({"worktree_root": "~/wt"}) == Path("~/wt").expanduser()
    monkeypatch.setenv("COORD_WORKTREE_ROOT", str(tmp_path / "env-wt"))
    assert coord.worktree_root({"worktree_root": "~/wt"}) == tmp_path / "env-wt"
    assert coord.DEFAULT_POLICY["worktree_root"] is None  # no user path baked into the default
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-cfg"))
    monkeypatch.setenv("COORD_HOME", str(tmp_path / "ch"))
    fresh = load_coord()
    assert fresh.CLAUDE_PROJECTS == tmp_path / "claude-cfg" / "projects"
    assert fresh.HOME == tmp_path / "ch"


def test_doctor_with_fakes(coord, monkeypatch, capsys):
    fakebin = make_fakebin(coord.tmp / "fakebin")
    git_dir = str(Path(subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()).parent)
    monkeypatch.setenv("PATH", f"{fakebin}:{git_dir}")
    monkeypatch.setitem(coord.PREREQS, "herdr", ([coord.HERDR, "--version"], (0, 9, 1), "panes", True))
    sock = coord.tmp / "herdr.sock"
    sock.touch()
    monkeypatch.setenv("HERDR_SOCKET_PATH", str(sock))
    run(coord, "repo", "add", "good", str(make_repo(coord.tmp / "good")))
    gone = make_repo(coord.tmp / "gone")
    run(coord, "repo", "add", "gone", str(gone))
    subprocess.run(["rm", "-rf", str(gone)], check=True)
    capsys.readouterr()
    assert coord.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "FAIL  repo gone" in out and "ok    repo good" in out
    assert "ok    claude" in out and "ok    herdr" in out and "ok    herdr socket" in out
    assert "warn  watcher" in out and "ok    policy tier complex" in out
    with coord.registry_edit() as reg:
        del reg["repos"]["gone"]
    run(coord, "doctor")
    (fakebin / "claude").write_text("#!/bin/sh\necho '2.0.1 (Claude Code)'\n")
    coord.atomic_write(coord.HOME / "policy.json", json.dumps({"tiers": {"routine": {"model": "gpt-x"}}}))
    capsys.readouterr()
    assert coord.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "FAIL  claude" in out and "older than 2.1.321" in out and "FAIL  policy tier routine" in out


def test_doctor_web_check(coord, monkeypatch, tmp_path):
    import socket

    monkeypatch.chdir(tmp_path)  # a relative socket path: AF_UNIX paths are capped near 104 bytes on macOS
    monkeypatch.setenv("HERDR_SOCKET_PATH", "h.sock")
    with socket.socket() as probe:  # a port the OS reports free (a fixed one may be held by the web tests' server)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("COORD_WEB_PORT", str(port))
    checks = {name: (level, detail) for level, name, detail in coord.check_web()}
    assert checks["web ui"][0] == "ok" and checks["web ui"][1].endswith("web/coord_web/server.py")
    assert checks["web herdr socket"][0] == "warn" and "--socket" in checks["web herdr socket"][1]
    assert checks["web port"] == ("info", f"127.0.0.1:{port} free")
    with socket.socket(socket.AF_UNIX) as herdr, socket.socket() as busy:
        herdr.bind("h.sock")
        herdr.listen()
        busy.bind(("127.0.0.1", port))
        busy.listen()
        checks = {name: (level, detail) for level, name, detail in coord.check_web()}
    assert checks["web herdr socket"] == ("ok", "h.sock accepts connections")
    assert checks["web port"][0] == "info" and "in use" in checks["web port"][1]
    monkeypatch.setattr(coord, "TOOL_DIR", tmp_path / "old-clone")
    assert coord.check_web() == [
        (
            "warn",
            "web ui",
            f"{tmp_path / 'old-clone/web/coord_web/server.py'} missing; this clone has no web UI "
            "(update it with git pull)",
        )
    ]


def test_doctor_warns_when_coord_web_is_not_linked(coord, monkeypatch, capsys):
    fakebin = make_fakebin(coord.tmp / "fakebin")
    monkeypatch.setenv("PATH", f"{fakebin}:/usr/bin:/bin")
    coord.main(["doctor"])
    out = capsys.readouterr().out
    assert f"warn  coord-web              not on PATH; run {coord.TOOL_DIR / 'scripts' / 'install.sh'}" in out
    assert "web ui" in out and "web port" in out


def test_coordinator_launcher_runs_with_no_extra_args(tmp_path):
    """Empty arrays under `set -u` (bash 3.2, macOS's /bin/bash, rejects a bare "${a[@]}"): every possibly empty
    array is guarded, and a plain launch with no arguments and no project reaches claude."""
    script = ROOT / "bin" / "coord-coordinator"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    text = script.read_text()
    for name in ("ARGS", "PROJECT_ENV", "PLUGIN_ARGS"):
        bare = text.replace(f'${{{name}[@]+"${{{name}[@]}}"}}', "")
        assert f'"${{{name}[@]}}"' not in bare, f"unguarded {name}"
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    (fakebin / "claude").write_text('#!/bin/sh\nfor a in "$@"; do echo "arg:$a"; done\necho "role:$COORD_ROLE"\n')
    (fakebin / "claude").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COORD_", "HERDR_"))}
    env.update(HERDR_ENV="1", PATH=f"{fakebin}:{os.environ['PATH']}")
    out = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert "arg:--model\narg:claude-opus-5-5" in out.stdout and "arg:--name\narg:coordinator" in out.stdout
    assert "role:coordinator" in out.stdout
    out = subprocess.run(["bash", str(script), "--resume", "s1"], capture_output=True, text=True, env=env)
    assert out.returncode == 0 and out.stdout.rstrip().endswith("arg:--resume\narg:s1\nrole:coordinator")


def install_env(tmp_path: Path) -> dict:
    fakebin = tmp_path / "fakebin"
    if not fakebin.exists():
        make_fakebin(fakebin)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COORD_", "HERDR_", "CLAUDE_CONFIG"))}
    env.update(HOME=str(tmp_path / "fakehome"), PATH=f"{fakebin}:{os.environ['PATH']}")
    return env


def install(tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / "install.sh"), *args], capture_output=True, text=True, env=install_env(tmp_path)
    )


def test_installer_dry_run_touches_nothing(tmp_path):
    (tmp_path / "fakehome").mkdir()
    out = install(tmp_path, "--dry-run")
    assert out.returncode == 0, out.stderr
    fakehome = tmp_path / "fakehome"
    assert f"would link {fakehome}/.local/bin/coord -> {ROOT}/bin/coord" in out.stdout
    assert f"would link {fakehome}/.local/bin/coord-web -> {ROOT}/bin/coord-web" in out.stdout
    assert "would create in COORD_HOME=" in out.stdout and "is not on PATH" in out.stdout
    assert list(fakehome.iterdir()) == []


def test_installer_is_idempotent_and_uninstall_keeps_state(tmp_path):
    fakehome = tmp_path / "fakehome"
    fakehome.mkdir()
    out = install(tmp_path, "--no-sync")
    assert out.returncode == 0, out.stdout + out.stderr
    link = fakehome / ".local" / "bin" / "coord"
    assert link.resolve() == (ROOT / "bin" / "coord").resolve()
    policy = fakehome / ".local" / "share" / "coord" / "policy.json"
    assert json.loads(policy.read_text())["max_active_workers"] == 10
    policy.write_text('{"max_active_workers": 1}\n')  # user edits survive a re-install
    out = install(tmp_path, "--no-sync")
    assert out.returncode == 0 and f"ok    {link}" in out.stdout and "already initialized" in out.stdout
    web = fakehome / ".local" / "bin" / "coord-web"
    assert f"ok    {web} -> {(ROOT / 'bin' / 'coord-web').resolve()}" in out.stdout
    helped = subprocess.run([str(web), "--help"], capture_output=True, text=True, cwd=tmp_path)  # any directory
    assert helped.returncode == 0 and "--socket" in helped.stdout and "coord web UI" in helped.stdout
    assert policy.read_text() == '{"max_active_workers": 1}\n'
    other = fakehome / ".local" / "bin" / "coord-coordinator"
    other.unlink()
    other.symlink_to(tmp_path / "another-clone")
    out = install(tmp_path, "--no-sync")
    assert out.returncode == 1 and "pass --force" in out.stderr
    assert install(tmp_path, "--no-sync", "--force").returncode == 0
    out = install(tmp_path, "--uninstall")
    assert out.returncode == 0 and not link.exists() and not other.is_symlink() and not web.is_symlink()
    assert policy.exists()  # state is never removed


def test_installer_refuses_missing_prerequisite(tmp_path):
    (tmp_path / "fakehome").mkdir()
    fakebin = make_fakebin(tmp_path / "fakebin", claude=None)
    env = install_env(tmp_path)
    # Hide only claude: the PATH dirs that hold it may also hold bash, dirname or python3 (e.g. /usr/bin), so link
    # every other command of those dirs into a dir of their own instead of dropping the dirs.
    keep = tmp_path / "keep"
    keep.mkdir()
    dirs = os.environ["PATH"].split(":")
    for d in dirs:
        if (Path(d) / "claude").exists():
            for exe in Path(d).iterdir():
                if exe.name != "claude" and not (keep / exe.name).exists():
                    (keep / exe.name).symlink_to(exe)
    env["PATH"] = ":".join([str(fakebin), *(d for d in dirs if not (Path(d) / "claude").exists()), str(keep)])
    out = subprocess.run(
        ["bash", str(ROOT / "scripts" / "install.sh"), "--no-sync"], capture_output=True, text=True, env=env
    )
    assert out.returncode == 1 and "FAIL  claude" in out.stdout and "claude" in out.stderr
    assert not (tmp_path / "fakehome" / ".local").exists()


def test_report_fields_validated_and_stored(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    monkeypatch.setenv("COORD_TASK_ID", tid)
    for state in ("ready_for_review", "failed", "blocked"):
        assert coord.main(["report", "--state", state, "--summary", "x"]) == 1
    assert "requires --headline" in capsys.readouterr().err
    assert coord.main(["report", "--state", "ready_for_review", "--headline", "h" * 161]) == 1
    assert coord.main(["report", "--state", "ready_for_review", "--headline", "two\nlines"]) == 1
    assert coord.main(["report", "--state", "running", "--summary", "x", "--link", "l" * 401]) == 1
    assert coord.main(["report", "--state", "running"]) == 1  # neither --summary nor --headline
    assert coord.read_report(tid) is None
    run(coord, "report", "--state", "running", "--summary", "step 1")  # progress needs no headline
    run(
        coord,
        *("report", "--state", "ready_for_review", "--headline", "h" * 160),
        *("--needs-user", "push the branch", "--needs-user", "run az login", "--link", "docs/x.md"),
    )
    rep = coord.read_report(tid)
    assert rep["headline"] == "h" * 160 and rep["summary"] == "h" * 160 and rep["seq"] == 2
    assert rep["needs_user"] == ["push the branch", "run az login"] and rep["links"] == ["docs/x.md"]
    assert "needs-you todos: #1, #2" in capsys.readouterr().out


def test_needs_user_becomes_deduplicated_todos(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    monkeypatch.setenv("COORD_TASK_ID", tid)
    final = ("report", "--state", "ready_for_review", "--headline", "done", "--needs-user", "push the branch")
    run(coord, *final)
    run(coord, *final)  # a repeated report does not repeat an open todo
    run(coord, "todo", "add", "--task", "t001", "--text", "push the branch")
    assert [(t["id"], t["task"], t["source"]) for t in coord.load_todos()] == [(1, tid, "report:1")]
    run(coord, "todo", "add", "--task", tid, "--text", "approve PR", "--cmd", "gh pr merge 7", "--where", "laptop")
    capsys.readouterr()
    run(coord, "todo", "list")
    assert capsys.readouterr().out == (
        f"#1 [{tid}] push the branch\n#2 [{tid}] approve PR (laptop)\n    gh pr merge 7\n"
    )
    run(coord, "todo", "done", "1")
    assert coord.main(["todo", "done", "1"]) == 1 and coord.main(["todo", "done", "9"]) == 1
    run(coord, *final)  # needed again after it was done: a new item, ids stay monotonic
    capsys.readouterr()
    run(coord, "todo", "list", "--json")
    assert [(t["id"], t["text"]) for t in json.loads(capsys.readouterr().out)] == [
        (2, "approve PR"),
        (3, "push the branch"),
    ]
    run(coord, "todo", "list", "--all")
    assert "[done " in capsys.readouterr().out
    run(coord, "status", "--no-sync")
    assert "open todos: 2" in capsys.readouterr().out
    assert coord.main(["todo", "add", "--task", "nope", "--text", "x"]) == 1
    with pytest.raises(SystemExit):
        coord.main(["todo", "add", "--task", tid, "--text", "x", "--where", "mars"])
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["todo", "done", "2"]) == 1 and coord.main(["todo", "add", "--task", tid, "--text", "y"]) == 1


def test_show_brief_and_status_headline(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    reg = coord.load_registry()
    plan = coord.plan_repos(reg, reg["tasks"][tid], coord.load_policy())
    coord.ensure_worktree(plan[0])
    with coord.registry_edit() as reg:
        reg["tasks"][tid]["worktrees"] = plan
    wt = Path(plan[0]["worktree"])
    (wt / "b.txt").write_text("two\n")
    subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
    subprocess.run(["git", "-C", str(wt), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "add b"])
    (coord.task_dir(tid) / "result.md").write_text("FULL RESULT BODY\n")
    monkeypatch.setenv("COORD_TASK_ID", tid)
    run(coord, "report", "--state", "ready_for_review", "--headline", "b added", "--needs-user", "push it")
    capsys.readouterr()
    run(coord, "show", tid, "--brief")
    out = capsys.readouterr().out
    assert "headline: b added" in out and "needs you:\n  - push it" in out and "add b" in out
    assert "1 file changed, 1 insertion(+)" in out and "UNVERIFIED" in out
    assert "FULL RESULT BODY" not in out and "recent events" not in out and "progress.md" not in out
    run(coord, "show", tid)
    assert "FULL RESULT BODY" in capsys.readouterr().out  # full output unchanged
    run(coord, "status", "--no-sync")
    out = capsys.readouterr().out
    assert "HEADLINE" in out and "b added" in out
    run(coord, "status", "--no-sync", "--json")
    assert json.loads(capsys.readouterr().out)[0]["headline"] == "b added"


def test_old_status_json_without_new_fields_loads(coord, capsys):
    tid = add_running_task(coord)
    old = {"task": tid, "state": "ready_for_review", "summary": "legacy", "ts": "2026-01-01T00:00:00", "seq": 1}
    coord.atomic_write(coord.task_dir(tid) / "status.json", json.dumps(old))
    coord.set_herdr([agent("w1:p9", "idle", 1)])
    coord.Watcher().reconcile()
    assert [e["text"] for e in inbox(coord)] == ["ready_for_review: legacy"]
    run(coord, "show", tid, "--brief")
    assert "headline: -" in capsys.readouterr().out
    run(coord, "status", "--no-sync")
    assert "HEADLINE" not in capsys.readouterr().out


def test_needs_user_todos_exist_before_the_report(coord, monkeypatch):
    tid = add_running_task(coord)
    monkeypatch.setenv("COORD_TASK_ID", tid)

    def broken(*a, **k):
        raise coord.CoordError("todo.jsonl unwritable")

    monkeypatch.setattr(coord, "add_todos", broken)
    assert coord.main(["report", "--state", "ready_for_review", "--headline", "h", "--needs-user", "push"]) == 1
    assert coord.read_report(tid) is None  # no report the watcher could see without its todos


def test_context_usage_from_latest_request(coord, monkeypatch):
    proj = coord.CLAUDE_PROJECTS / "p"
    proj.mkdir(parents=True)
    rows = [
        {
            "type": "assistant",
            "requestId": "r1",
            "message": {
                "model": "claude-opus-5-5",
                "usage": {
                    "input_tokens": 10,
                    "cache_read_input_tokens": 50_000,
                    "cache_creation_input_tokens": 0,
                    "output_tokens": 5,
                },
            },
        },
        {
            "type": "assistant",
            "requestId": "r2",
            "message": {
                "model": "claude-opus-5-5",
                "usage": {
                    "input_tokens": 1_000,
                    "cache_read_input_tokens": 200_000,
                    "cache_creation_input_tokens": 11_000,
                    "output_tokens": 9,
                },
            },
        },
    ]
    (proj / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    ctx = coord.observe_session("s1")["context"]
    assert ctx == {"tokens": 212_000, "window": 1_000_000}
    assert coord.context_text(ctx) == "212k/1M 21%"
    assert coord.context_text(None) == "-"
    assert coord.context_window("claude-haiku-5-5") == 1_000_000
    assert coord.context_window("claude-haiku-4-5-20251001") == 200_000
    monkeypatch.setenv("COORD_CONTEXT_WINDOW", "500000")
    assert coord.context_window("claude-opus-5-5") == 500_000


def test_verify_reports_safety_fallback_not_mismatch(coord):
    proj = coord.CLAUDE_PROJECTS / "p"
    proj.mkdir(parents=True)

    def turn(requested, model):
        return {"type": "assistant", "requestedModel": requested, "effort": "high", "message": {"model": model}}

    rows = {
        "ok": [turn("claude-fable-5-2", "claude-fable-5-2")],
        "fallback": [turn("claude-fable-5-2", "claude-fable-5-2"), turn("claude-fable-5-2", "claude-opus-4-8")],
        "stays": [turn("claude-fable-5-2", "claude-opus-4-8"), turn("claude-opus-4-8", "claude-opus-4-8")],
        "wrong": [turn("claude-opus-5-5", "claude-opus-5-5")],
    }
    for sid, entries in rows.items():
        (proj / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in entries) + "\n")
    task = {"model": "claude-fable-5-2", "effort": "high"}
    verdicts = {sid: coord.verify_verdict(task, coord.observe_session(sid)) for sid in rows}
    assert verdicts == {
        "ok": "OK",
        "fallback": "FALLBACK (claude-opus-4-8)",
        "stays": "FALLBACK (claude-opus-4-8)",
        "wrong": "MISMATCH",
    }
    assert coord.verify_verdict(task, coord.observe_session("missing")) == "UNVERIFIED (no turn yet)"


def test_ownership_line_in_brief(coord):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    run(coord, "task", "add", "--title", "x", "--repo", "r", "--ownership", "minimal diff; the user owns this code")
    run(coord, "task", "add", "--title", "y", "--repo", "r")
    reg = coord.load_registry()
    briefs = {
        t: coord.render_brief(reg, reg["tasks"][t], coord.plan_repos(reg, reg["tasks"][t], {})) for t in reg["tasks"]
    }
    assert "## Ownership\nminimal diff; the user owns this code\n" in briefs["t001-x"]
    assert "## Ownership" not in briefs["t002-y"]


def test_brief_does_not_repeat_the_title_as_objective(coord):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    run(coord, "task", "add", "--title", "Fix the parser", "--repo", "r")
    run(coord, "task", "add", "--title", "y", "--repo", "r", "--objective", "Make empty input return []")
    reg = coord.load_registry()
    briefs = [coord.render_brief(reg, t, coord.plan_repos(reg, t, {})) for t in reg["tasks"].values()]
    assert briefs[0].count("Fix the parser") == 1 and "## Objective" not in briefs[0]
    assert "## Objective\nMake empty input return []\n" in briefs[1]


# ---------------------------------------------------------------- workstreams


def make_stream(coord, name="map", repo="r"):
    if repo not in coord.load_registry()["repos"]:
        run(coord, "repo", "add", repo, str(make_repo(coord.tmp / f"repo-{repo}")))
    run(coord, "stream", "add", name, "--repo", repo, "--description", "the map project")


def test_stream_add_validates_and_never_overwrites(coord, capsys):
    make_stream(coord)
    d = coord.HOME / "streams" / "map"
    rec = json.loads((d / "stream.json").read_text())
    assert (rec["name"], rec["repos"], rec["description"]) == ("map", ["r"], "the map project")
    headings = [ln for ln in (d / "ledger.md").read_text().splitlines() if ln.startswith("## ")]
    assert headings == ["## Next", "## State", "## Decisions", "## Facts", "## Log"]
    before = (d / "ledger.md").read_text()
    assert coord.main(["stream", "add", "map", "--repo", "r"]) == 1  # exists, also with identical args
    assert coord.main(["stream", "add", "map", "--repo", "r", "--description", "the map project"]) == 1
    assert (d / "ledger.md").read_text() == before
    for bad in ("Map", "1map", "has_underscore", "m" * 33):
        assert coord.main(["stream", "add", bad, "--repo", "r"]) == 1
    assert coord.main(["stream", "add", "other", "--repo", "nope"]) == 1
    assert not (coord.HOME / "streams" / "other").exists()
    run(coord, "stream", "add", "m" * 32, "--repo", "r")  # max length is fine
    with pytest.raises(SystemExit):
        coord.main(["stream", "--help"])
    assert "add" in capsys.readouterr().out


def test_stream_note_replace_append_and_facts_need_source(coord):
    make_stream(coord)
    ledger = coord.HOME / "streams" / "map" / "ledger.md"
    run(coord, "stream", "note", "map", "--section", "next", "--text", "ship phase 1")
    run(coord, "stream", "note", "map", "--section", "next", "--text", "ship phase 2")
    run(coord, "stream", "note", "map", "--section", "state", "--text", "line one\nline two")
    run(coord, "stream", "note", "map", "--section", "decisions", "--text", "use A", "--source", "user")
    run(coord, "stream", "note", "map", "--section", "decisions", "--text", "no B")
    run(coord, "stream", "note", "map", "--section", "log", "--text", "kicked off")
    today = coord.datetime.now().date().isoformat()
    head, bodies = coord.parse_ledger(ledger.read_text())
    assert bodies["next"] == "ship phase 2"  # replaced, not appended
    assert bodies["state"] == "line one\nline two"
    assert bodies["decisions"] == f"- {today} use A (source: user)\n- {today} no B"
    assert bodies["log"] == f"- {today} kicked off"
    assert "the map project" in head
    text = ledger.read_text()
    assert [ln for ln in text.splitlines() if ln.startswith("## ")] == [
        "## Next",
        "## State",
        "## Decisions",
        "## Facts",
        "## Log",
    ]
    before = text
    assert coord.main(["stream", "note", "map", "--section", "facts", "--text", "x is 3"]) == 1
    assert coord.main(["stream", "note", "map", "--section", "facts", "--text", "x is 3", "--source", " "]) == 1
    assert ledger.read_text() == before
    run(coord, "stream", "note", "map", "--section", "facts", "--text", "x is 3", "--source", "git log abc")
    assert f"- {today} x is 3 (source: git log abc)" in ledger.read_text()
    assert coord.main(["stream", "note", "nope", "--section", "log", "--text", "x"]) == 1
    assert (
        coord.main(["stream", "note", "map", "--section", "log", "--text", "a\nb"]) == 1
    )  # appended bullets: one line
    assert coord.main(["stream", "note", "map", "--section", "state", "--text", "## Facts"]) == 1
    with pytest.raises(SystemExit):
        coord.main(["stream", "note", "map", "--section", "bogus", "--text", "x"])


def test_stream_list_and_show(coord, capsys):
    make_stream(coord)
    run(coord, "stream", "add", "quiet", "--repo", "r")
    run(coord, "stream", "note", "map", "--section", "next", "--text", "ship it\nthen rest")
    run(coord, "task", "add", "--title", "build", "--repo", "r", "--stream", "map", "--id", "t-build")
    run(coord, "task", "add", "--title", "old", "--repo", "r", "--stream", "map", "--id", "t-old")
    run(coord, "task", "add", "--title", "free", "--repo", "r", "--id", "t-free")
    run(coord, "set", "t-old", "--state", "cancelled")
    run(coord, "todo", "add", "--stream", "map", "--text", "approve")
    run(coord, "todo", "add", "--task", "t-free", "--text", "unrelated")
    capsys.readouterr()
    run(coord, "stream", "list")
    lines = capsys.readouterr().out.splitlines()
    today = coord.datetime.now().date().isoformat()
    assert lines[0] == f"map  repos=r  updated={today}  todos=1  tasks=1  next: ship it"
    assert lines[1].startswith("quiet  repos=r") and lines[1].endswith("todos=0  tasks=0  next: -")
    run(coord, "stream", "show", "map")
    out = capsys.readouterr().out
    assert "## Next" in out and "ship it" in out
    assert "t-build  planned  build" in out and "t-old  cancelled  old" in out and "t-free" not in out
    assert "#1 [-] approve" in out and "unrelated" not in out
    run(coord, "stream", "show", "map", "--ledger-only")
    out = capsys.readouterr().out
    assert "## Next" in out and "t-build" not in out and "approve" not in out
    assert coord.main(["stream", "show", "nope"]) == 1


def test_todo_inherits_task_stream_and_stream_without_task(coord, capsys):
    make_stream(coord)
    make_stream(coord, "bap")
    run(coord, "task", "add", "--title", "build", "--repo", "r", "--stream", "map", "--id", "t-build")
    run(coord, "todo", "add", "--task", "t-build", "--text", "inherits")
    run(coord, "todo", "add", "--task", "t-build", "--stream", "bap", "--text", "overrides")
    run(coord, "todo", "add", "--stream", "bap", "--text", "no task", "--cmd", "echo hi")
    run(coord, "todo", "add", "--stream", "bap", "--text", "no task")  # deduplicated
    assert [(t["id"], t["task"], t["stream"]) for t in coord.load_todos()] == [
        (1, "t-build", "map"),
        (2, "t-build", "bap"),
        (3, None, "bap"),
    ]
    assert coord.main(["todo", "add", "--text", "neither"]) == 1
    assert coord.main(["todo", "add", "--stream", "nope", "--text", "x"]) == 1
    assert coord.main(["todo", "add", "--task", "t-build", "--stream", "nope", "--text", "x"]) == 1
    capsys.readouterr()
    run(coord, "todo", "list")
    assert capsys.readouterr().out == (
        "#1 [map] [t-build] inherits\n#2 [bap] [t-build] overrides\n#3 [bap] [-] no task\n    echo hi\n"
    )
    run(coord, "todo", "list", "--stream", "bap")
    assert capsys.readouterr().out.count("#") == 2
    assert coord.main(["todo", "list", "--stream", "nope"]) == 1


def test_worker_report_todo_inherits_stream(coord, monkeypatch):
    add_running_task(coord)
    make_stream(coord)
    tid = next(iter(coord.load_registry()["tasks"]))
    with coord.registry_edit() as reg:
        reg["tasks"][tid]["stream"] = "map"
    monkeypatch.setenv("COORD_TASK_ID", tid)
    run(coord, "report", "--state", "ready_for_review", "--headline", "done", "--needs-user", "push it")
    assert [(t["task"], t["stream"]) for t in coord.load_todos()] == [(tid, "map")]


def test_status_stream_column_and_filter(coord, capsys):
    make_stream(coord)
    run(coord, "task", "add", "--title", "in", "--repo", "r", "--stream", "map", "--id", "t-in")
    run(coord, "task", "add", "--title", "out", "--repo", "r", "--id", "t-out")
    assert coord.main(["task", "add", "--title", "bad", "--repo", "r", "--stream", "nope"]) == 1
    assert "t-bad" not in json.dumps(coord.load_registry()["tasks"])
    capsys.readouterr()
    run(coord, "status", "--no-sync")
    out = capsys.readouterr().out
    assert "STREAM" in out and "t-in" in out and "t-out" in out
    run(coord, "status", "--no-sync", "--stream", "map", "--json")
    rows = json.loads(capsys.readouterr().out)
    assert [(r["task"], r["stream"]) for r in rows] == [("t-in", "map")]
    run(coord, "status", "--no-sync", "--json")
    assert {r["task"]: r["stream"] for r in json.loads(capsys.readouterr().out)} == {"t-in": "map", "t-out": "-"}
    assert coord.main(["status", "--no-sync", "--stream", "nope"]) == 1


def test_records_without_stream_still_work(coord, capsys):
    tid = add_running_task(coord)
    with coord.registry_edit() as reg:
        reg["tasks"][tid].pop("stream", None)  # a record from before streams
    coord.append_line(
        coord.HOME / "todo.jsonl",
        {
            "op": "add",
            "id": 1,
            "ts": "x",
            "task": tid,
            "text": "legacy",
            "cmd": None,
            "where": None,
            "source": "coordinator",
        },
    )
    capsys.readouterr()
    run(coord, "todo", "list")
    assert capsys.readouterr().out == f"#1 [{tid}] legacy\n"
    run(coord, "status", "--no-sync")
    assert tid in capsys.readouterr().out
    run(coord, "todo", "add", "--task", tid, "--text", "new")
    assert coord.load_todos()[1]["stream"] is None


def test_workers_cannot_manage_streams(coord, monkeypatch):
    make_stream(coord)
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["stream", "add", "x", "--repo", "r"]) == 1
    assert coord.main(["stream", "note", "map", "--section", "log", "--text", "x"]) == 1


def test_stream_description_must_be_one_line(coord):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo-r")))
    assert coord.main(["stream", "add", "map", "--repo", "r", "--description", "x\n## Next\n- injected"]) == 1
    assert not (coord.HOME / "streams" / "map").exists()


def test_stream_list_skips_broken_records_and_says_when_empty(coord, capsys):
    capsys.readouterr()
    run(coord, "stream", "list")
    assert capsys.readouterr().out == "no streams\n"
    for name, body in (("empty", ""), ("noname", "{}"), ("junk", "[1]")):
        (coord.HOME / "streams" / name).mkdir(parents=True)
        (coord.HOME / "streams" / name / "stream.json").write_text(body)
    run(coord, "stream", "list")
    cap = capsys.readouterr()
    assert cap.out == "no streams\n" and cap.err.count("skipping unreadable") == 3
    make_stream(coord)
    capsys.readouterr()
    run(coord, "stream", "list")
    assert capsys.readouterr().out.startswith("map  repos=r")
    assert coord.main(["stream", "show", "empty"]) == 1  # a broken record is an unknown stream, not a crash


def test_todo_dedup_merges_missing_stream_with_task_stream(coord, monkeypatch):
    tid = add_running_task(coord)
    make_stream(coord)
    make_stream(coord, "bap")
    monkeypatch.setenv("COORD_TASK_ID", tid)
    run(coord, "report", "--state", "running", "--summary", "s", "--needs-user", "push it")  # task has no stream
    run(coord, "todo", "add", "--task", tid, "--stream", "map", "--text", "push it")
    assert [t["id"] for t in coord.load_todos()] == [1]
    run(coord, "todo", "add", "--task", tid, "--stream", "bap", "--text", "push it")  # merges with the same open item
    assert len(coord.load_todos()) == 1
    run(coord, "todo", "add", "--stream", "map", "--text", "solo")  # no task: streams must match
    run(coord, "todo", "add", "--stream", "bap", "--text", "solo")
    assert [(t["stream"], t["text"]) for t in coord.load_todos()][1:] == [("map", "solo"), ("bap", "solo")]


# ----------------------------------------------------------- herdr call log


def herdr_calls(coord):
    path = Path(os.environ["FAKE_HERDR_STATE"] + ".calls")
    calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    path.unlink(missing_ok=True)
    return [c for c in calls if c[:2] not in (["agent", "list"], ["pane", "get"])]


# ------------------------------------------------- set / close / reopen


def finished_worker(coord, monkeypatch, live="exited"):
    """A task whose worker reported; its pane is still there, with the agent exited or in the given state."""
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    tid = add_running_task(coord)
    with coord.registry_edit() as reg:
        reg["tasks"][tid]["worker"]["tab_id"] = "w1:t9"
        coord.set_state(reg["tasks"][tid], "ready_for_review")
    coord.set_herdr([] if live == "exited" else [agent("w1:p9", live, 1)], panes=["w1:p9"])
    herdr_calls(coord)
    return tid


def test_set_takes_a_positional_state_and_says_what_is_missing(coord, monkeypatch, capsys):
    tid = finished_worker(coord, monkeypatch)
    assert coord.main(["set", tid]) == 1
    assert "give the new state" in capsys.readouterr().err
    assert coord.main(["set", tid, "validated"]) == 1
    assert "validated needs --evidence" in capsys.readouterr().err
    assert coord.main(["set", tid, "failed", "--state", "validated"]) == 1
    assert coord.load_registry()["tasks"][tid]["state"] == "ready_for_review"
    run(coord, "set", tid, "validated", "--evidence", "PASS; pytest (exit 0)")
    task = coord.load_registry()["tasks"][tid]
    assert task["state"] == "validated" and task["validation_evidence"][0]["evidence"].startswith("PASS")
    run(coord, "set", tid, "--state", "failed", "--note", "old spelling still works")
    assert coord.load_registry()["tasks"][tid]["state"] == "failed"


def test_validated_closes_the_worker_unless_kept_open(coord, monkeypatch, capsys):
    tid = finished_worker(coord, monkeypatch)
    run(coord, "set", tid, "validated", "--evidence", "PASS", "--keep-open")
    assert coord.load_registry()["tasks"][tid]["worker"]["status"] == "prompted" and herdr_calls(coord) == []
    run(coord, "set", tid, "ready_for_review")
    capsys.readouterr()
    run(coord, "set", tid, "validated")  # earlier evidence counts
    assert "worker closed, slot freed" in capsys.readouterr().out
    assert coord.load_registry()["tasks"][tid]["worker"]["status"] == "closed"
    assert ["tab", "close", "w1:t9"] in herdr_calls(coord)


def test_validated_leaves_a_working_worker_open_and_says_so(coord, monkeypatch, capsys):
    tid = finished_worker(coord, monkeypatch, live="working")
    run(coord, "set", tid, "validated", "--evidence", "PASS")
    out = capsys.readouterr().out
    assert "worker left open" in out and f"coord close {tid}" in out
    task = coord.load_registry()["tasks"][tid]
    assert task["state"] == "validated" and task["worker"]["status"] == "prompted"


def test_close_before_a_verdict_says_the_review_is_still_open(coord, monkeypatch, capsys):
    tid = finished_worker(coord, monkeypatch)
    run(coord, "close", tid)
    out = capsys.readouterr().out
    assert "worker closed" in out and "no verdict yet" in out
    assert coord.main(["prompt", tid, "one more thing"]) == 1
    assert f"coord relaunch {tid} --message" in capsys.readouterr().err


def test_relaunch_reopens_a_validated_task_but_not_a_cancelled_one(coord, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    tid = finished_worker(coord, monkeypatch)
    run(coord, "set", tid, "validated", "--evidence", "PASS")
    run(coord, "relaunch", tid, "--message", "follow-up: also update the docs")
    task = coord.load_registry()["tasks"][tid]
    assert task["state"] == "running" and task["worker"]["status"] == "prompted"
    prompts = [c for c in herdr_calls(coord) if c[:2] == ["agent", "prompt"]]
    assert "follow-up: also update the docs" in prompts[-1][3]
    run(coord, "set", tid, "cancelled")
    assert coord.main(["relaunch", tid]) == 1
    assert "is cancelled" in capsys.readouterr().err


def test_prompt_reopens_a_validated_task_whose_worker_was_kept(coord, monkeypatch):
    tid = finished_worker(coord, monkeypatch, live="idle")
    run(coord, "set", tid, "validated", "--evidence", "PASS", "--keep-open")
    run(coord, "prompt", tid, "also bump the changelog")
    assert coord.load_registry()["tasks"][tid]["state"] == "running"


def test_status_says_how_long_a_review_has_waited(coord):
    tid = add_running_task(coord)
    with coord.registry_edit() as reg:
        task = reg["tasks"][tid]
        coord.set_state(task, "ready_for_review")
        task["updated"] = datetime.fromtimestamp(time.time() - 3 * 86400 - 60, UTC).isoformat()
    reg = coord.load_registry()
    assert coord.next_action(reg, reg["tasks"][tid], "gone", {}).endswith("(waiting 3d)")


# ------------------------------------------------------ capacity / overlap


def test_overlap_blocks_only_on_work_in_flight(coord, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    run(coord, "repo", "add", "m", str(make_repo(coord.tmp / "mono")))
    run(coord, "task", "add", "--id", "a", "--title", "a", "--repo", "m")
    run(coord, "task", "add", "--id", "b", "--title", "b", "--repo", "m")
    with coord.registry_edit() as reg:
        coord.set_state(reg["tasks"]["a"], "running")
    assert coord.main(["launch", "b"]) == 1
    assert "ownership conflict" in capsys.readouterr().err
    with coord.registry_edit() as reg:
        coord.set_state(reg["tasks"]["a"], "ready_for_review")
    run(coord, "launch", "b")
    assert "paths overlap with a (ready_for_review" in capsys.readouterr().out
    assert coord.load_registry()["tasks"]["b"]["state"] == "running"


def test_cap_names_the_finished_idle_workers_and_ignores_closed_ones(coord, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    tid = add_running_task(coord, "one", pane="w1:p1", session="s-1")
    run(coord, "task", "add", "--id", "two", "--title", "two", "--repo", "r", "--readonly")
    run(coord, "task", "add", "--id", "next", "--title", "next", "--repo", "r", "--readonly")
    with coord.registry_edit() as reg:
        reg["tasks"]["two"]["worker"] = {**reg["tasks"][tid]["worker"], "pane_id": "w1:p2", "session_id": "s-2"}
        coord.set_state(reg["tasks"]["two"], "running")
        coord.set_state(reg["tasks"][tid], "ready_for_review")
    policy = {**coord.load_policy(), "max_active_workers": 2}
    agents = {a["pane_id"]: a for a in (agent("w1:p1", "idle", 1, "s-1"), agent("w1:p2", "working", 2, "s-2"))}
    reg = coord.load_registry()
    with pytest.raises(
        coord.CoordError, match=rf"2 active workers \(max 2\); finished and idle: {tid} \(ready_for_review\)"
    ):
        coord.check_capacity(reg, reg["tasks"]["next"], agents, policy, False)
    reg["tasks"][tid]["worker"]["status"] = "closed"
    coord.check_capacity(reg, reg["tasks"]["next"], agents, policy, False)


# ------------------------------------------------------------ inbox noise


def test_inbox_leaves_out_finished_tasks_and_collapses_to_the_newest_per_task(coord, capsys):
    done = add_running_task(coord, "done", pane="w1:p1")
    run(coord, "task", "add", "--id", "open", "--title", "open", "--repo", "r", "--readonly")
    w = coord.Watcher()
    w.notify(done, "k1", "ready_for_review", "old news")
    w.notify("open", "k2", "idle_no_report", "turn ended")
    w.notify("open", "k3", "blocked_dialog", "at a dialog")
    w.notify("open", "k4", "ready_for_review", "done; tests green")
    run(coord, "set", done, "validated", "--evidence", "PASS", "--keep-open")
    assert [e["id"] for e in coord.unread_inbox(coord.ACTIONABLE_KINDS)] == [2, 3, 4]
    assert [e["id"] for e in coord.unread_inbox(settled=True)] == [1, 2, 3, 4]
    capsys.readouterr()
    run(coord, "status")
    assert "unread notifications: 3 (3 actionable)" in capsys.readouterr().out
    run(coord, "inbox", "--wait", "--actionable", "--batch", "0")
    out = capsys.readouterr().out
    assert out.count("[open]") == 1 and "ready_for_review: done; tests green (+2 earlier)" in out
    assert "[done]" not in out and "+1 entries of validated or cancelled tasks marked read" in out
    assert coord.inbox_cursor() == 4
    run(coord, "inbox", "--all")
    assert capsys.readouterr().out.count("\n") == 4  # history keeps every entry


# ------------------------------------------------------------------ hooks


def hook(coord, monkeypatch, event, payload):
    """Run `coord hook <event>` with a hook payload on stdin; return its exit code (2 = keep the turn going)."""
    import io

    monkeypatch.setattr(sys, "stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    try:
        return coord.main(["hook", event])
    except SystemExit as exc:
        return exc.code


def test_session_start_hook_restores_the_coordinator_after_a_compaction(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "working", 1)])
    monkeypatch.setenv("COORD_ROLE", "coordinator")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(coord.tmp))  # resumed outside the toolkit folder
    started = []
    monkeypatch.setattr(coord, "cmd_watch", lambda args: started.append(args.action))
    capsys.readouterr()
    assert hook(coord, monkeypatch, "session-start", {"session_id": "c-1", "source": "compact"}) == 0
    out = capsys.readouterr().out
    assert "you are the coordinator (compact)" in out and "read that file now" in out
    assert str(ROOT / "prompts" / "coordinator.md") in out
    assert started == ["start"] and "watcher: was stopped, started now" in out
    assert "wake-up: NOT armed" in out and "coord inbox --wait --actionable" in out
    assert f"task {tid}: running, worker working -> wait (watcher will notify)" in out
    assert "0 unread actionable notification(s); 0 open todo(s)" in out
    assert coord.load_registry()["coordinator"]["session_id"] == "c-1"  # re-registered without being asked

    coord.set_herdr([agent("w1:p9", "idle", 2)])
    monkeypatch.setenv("COORD_TASK_ID", tid)
    run(coord, "report", "--state", "ready_for_review", "--headline", "done")  # not yet folded into the registry
    monkeypatch.delenv("COORD_TASK_ID")
    capsys.readouterr()
    assert hook(coord, monkeypatch, "session-start", {"session_id": "c-1", "source": "resume"}) == 0
    assert f"task {tid}: ready_for_review, worker idle -> show --brief" in capsys.readouterr().out

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    with coord.locked(coord.HOME / "inbox.wait.lock"):  # a wait is armed
        assert hook(coord, monkeypatch, "session-start", {"session_id": "c-1", "source": "resume"}) == 0
    out = capsys.readouterr().out
    assert "read that file now" not in out and "watcher: running (pid 4242)" in out and "wake-up: armed" in out
    assert started == ["start", "start"]  # only the two passes above, while it was stopped


def test_session_start_hook_knows_the_recorded_coordinator_without_the_launcher(coord, monkeypatch, capsys):
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    with coord.registry_edit() as reg:
        reg["coordinator"] = {"session_id": "c-1"}
    capsys.readouterr()
    assert hook(coord, monkeypatch, "session-start", {"session_id": "other", "source": "startup"}) == 0
    assert capsys.readouterr().out == ""  # any other Claude session on this machine: silent
    assert hook(coord, monkeypatch, "session-start", {"session_id": "c-1", "source": "resume"}) == 0
    assert "you are the coordinator (resume)" in capsys.readouterr().out


def test_session_start_hook_points_a_compacted_worker_at_its_brief(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    monkeypatch.setenv("COORD_ROLE", "worker")
    monkeypatch.setenv("COORD_TASK_ID", tid)
    capsys.readouterr()
    assert hook(coord, monkeypatch, "session-start", {"source": "startup"}) == 0
    assert capsys.readouterr().out == ""  # a fresh worker gets the kickoff prompt instead
    assert hook(coord, monkeypatch, "session-start", {"source": "compact"}) == 0
    out = capsys.readouterr().out
    assert f"worker for task {tid}" in out and str(coord.task_dir(tid) / "brief.md") in out


def test_stop_hook_asks_a_worker_for_its_report_once(coord, monkeypatch, capsys):
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    tid = add_running_task(coord)
    coord.set_herdr([agent("w1:p9", "idle", 1)])
    coord.task_dir(tid).mkdir(parents=True, exist_ok=True)
    run(coord, "prompt", tid, "also handle the empty case")  # an instruction: a report is now due
    monkeypatch.setenv("COORD_ROLE", "worker")
    monkeypatch.setenv("COORD_TASK_ID", tid)
    capsys.readouterr()
    assert hook(coord, monkeypatch, "stop", {"stop_hook_active": False}) == 2
    assert "ending without a report" in capsys.readouterr().err
    assert hook(coord, monkeypatch, "stop", {"stop_hook_active": True}) == 0  # never twice in a row
    run(coord, "report", "--state", "running", "--summary", "halfway")
    assert hook(coord, monkeypatch, "stop", {}) == 2  # progress is not an outcome
    run(coord, "report", "--state", "ready_for_review", "--headline", "done")
    capsys.readouterr()
    assert hook(coord, monkeypatch, "stop", {}) == 0 and capsys.readouterr().err == ""


def test_stop_hook_keeps_the_coordinator_until_the_wake_up_is_armed(coord, monkeypatch, capsys):
    tid = add_running_task(coord)
    monkeypatch.setenv("COORD_ROLE", "coordinator")
    capsys.readouterr()
    assert hook(coord, monkeypatch, "stop", {}) == 2
    err = capsys.readouterr().err
    assert tid in err and "no wake-up is armed" in err and "run_in_background" in err
    with coord.locked(coord.HOME / "inbox.wait.lock"):
        assert hook(coord, monkeypatch, "stop", {}) == 0
    run(coord, "set", tid, "ready_for_review")  # nothing in flight: nothing to wait for
    assert hook(coord, monkeypatch, "stop", {}) == 0


def test_hooks_never_fail_a_session(coord, monkeypatch, capsys):
    monkeypatch.setenv("COORD_ROLE", "coordinator")
    assert hook(coord, monkeypatch, "stop", "not json") == 0
    assert "skipped" in capsys.readouterr().err
    monkeypatch.delenv("COORD_ROLE")
    assert hook(coord, monkeypatch, "stop", "") == 0 and hook(coord, monkeypatch, "session-start", "[]") == 0
    assert capsys.readouterr().out == ""


def test_coord_hooks_plugin_layout():
    plugin = ROOT / "plugins" / "coord-hooks"
    assert json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["name"] == "coord-hooks"
    hooks = json.loads((plugin / "hooks" / "hooks.json").read_text())["hooks"]
    assert hooks["SessionStart"][0]["matcher"] == "startup|resume|compact"
    for event, arg in (("SessionStart", "session-start"), ("Stop", "stop")):
        command = hooks[event][0]["hooks"][0]["command"]
        assert command.endswith(f'/../../bin/coord" hook {arg}') and "${CLAUDE_PLUGIN_ROOT}" in command
    assert (plugin / ".." / ".." / "bin" / "coord").resolve() == (ROOT / "bin" / "coord").resolve()


# ------------------------------------------------------- startup dialogs

ADD_DIR_SCREEN = "Adding a new directory:\n\n /x/tasks/t\n\n This session hasn't worked here before.\n ❯ No, exit\n"


def test_launch_names_the_startup_dialog_and_the_lasting_fix(coord, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    for tid, screen, expected in (
        (
            "a",
            ADD_DIR_SCREEN.replace("/x/tasks/t", str(coord.HOME / "tasks" / "a")),
            f"runs `claude` once in {coord.HOME / 'tasks'}",
        ),
        ("b", "Do you trust the files in this folder?", "folder-trust dialog for the repository"),
        ("c", "something else", "coord peek c"),
    ):
        run(coord, "task", "add", "--id", tid, "--title", tid, "--repo", "r", "--readonly")
        coord.set_herdr([], start_error="agent_not_ready", screen=screen)
        capsys.readouterr()
        assert coord.main(["launch", tid]) == 1
        err = capsys.readouterr().err
        assert "agent_not_ready" in err and expected in err and f"coord kick {tid}" in err
        assert coord.load_registry()["tasks"][tid]["state"] == "blocked"


def test_add_dir_hint_names_the_folder_on_screen(coord, monkeypatch):
    repo = "/x/repos/untrusted"
    screen = f"Adding a new directory:\n {repo}\n\n This session hasn't worked here before.\n"
    monkeypatch.setattr(coord, "herdr", lambda *a, **k: screen)
    hint = coord.start_failure_hint("t", "p1")
    assert f"dialog for {repo}." in hint and f"`claude` once in {repo}" in hint
    assert str(coord.HOME / "tasks") not in hint


def test_doctor_warns_when_a_registered_repo_is_not_trusted(coord, capsys):
    path = make_repo(coord.tmp / "repo")
    run(coord, "repo", "add", "r", str(path))
    coord.CLAUDE_JSON.write_text(json.dumps({"projects": {str(path.parent): {"hasTrustDialogAccepted": True}}}))
    coord.main(["doctor"])
    assert "warn  repo r trust" in capsys.readouterr().out  # a trusted folder above a repo is not enough
    coord.CLAUDE_JSON.write_text(json.dumps({"projects": {str(path): {"hasTrustDialogAccepted": True}}}))
    coord.main(["doctor"])
    assert "repo r trust" not in capsys.readouterr().out


def test_doctor_warns_when_the_task_folder_is_not_trusted(coord, capsys):
    tasks = coord.HOME / "tasks"
    assert coord.folder_trusted(tasks) is None  # no Claude Code records: say nothing
    coord.CLAUDE_JSON.write_text(json.dumps({"projects": {str(tasks.parent): {"hasTrustDialogAccepted": False}}}))
    assert coord.folder_trusted(tasks) is False
    coord.main(["doctor"])
    assert "warn  task folder trust" in capsys.readouterr().out
    coord.CLAUDE_JSON.write_text(json.dumps({"projects": {str(tasks.parent): {"hasTrustDialogAccepted": True}}}))
    assert coord.folder_trusted(tasks) is True  # trust of a folder above covers it
    coord.main(["doctor"])
    assert "task folder trust" not in capsys.readouterr().out


# ------------------------------------------------------------------ todos


def test_todo_done_takes_several_numbers_or_a_task(coord, capsys):
    tid = add_running_task(coord)
    for text in ("push the branch", "rotate the key", "answer Q1", "merge PR 3"):
        run(coord, "todo", "add", "--task", tid, "--text", text)
    run(coord, "todo", "done", "1", "3")
    assert [t["id"] for t in coord.open_todos()] == [2, 4]
    assert coord.main(["todo", "done", "2", "9"]) == 1  # one wrong number: nothing is marked
    assert "no todo #9" in capsys.readouterr().err and [t["id"] for t in coord.open_todos()] == [2, 4]
    assert coord.main(["todo", "done"]) == 1
    run(coord, "todo", "done", "--task", tid)
    assert coord.open_todos() == []
    capsys.readouterr()
    run(coord, "todo", "done", "--task", tid)
    assert "no open todos" in capsys.readouterr().out


# ---------------------------------------------------------------- archive


def test_archive_moves_settled_tasks_and_restore_brings_them_back(coord, capsys):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    for tid in ("old", "fresh", "needed", "todo", "live", "waiting"):
        run(coord, "task", "add", "--id", tid, "--title", tid, "--repo", "r", "--readonly")
    run(coord, "task", "add", "--id", "dep", "--title", "dep", "--repo", "r", "--readonly", "--depends-on", "needed")
    run(coord, "todo", "add", "--task", "todo", "--text", "push it")
    long_ago = datetime.fromtimestamp(time.time() - 30 * 86400, UTC).isoformat()
    with coord.registry_edit() as reg:
        for tid in ("old", "fresh", "needed", "todo", "live"):
            coord.set_state(reg["tasks"][tid], "validated")
            if tid != "fresh":
                reg["tasks"][tid]["updated"] = long_ago
        reg["tasks"]["live"]["worker"] = {"pane_id": "w1:p1", "status": "prompted"}
        reg["tasks"]["waiting"]["updated"] = long_ago  # planned: never archived
    before = coord.load_registry()
    capsys.readouterr()
    run(coord, "archive", "--dry-run")
    assert "1 task(s) can be archived" in capsys.readouterr().out and coord.load_registry() == before
    run(coord, "archive")
    assert "archived 1 task(s)" in capsys.readouterr().out
    assert set(coord.load_registry()["tasks"]) == set(before["tasks"]) - {"old"}
    assert coord.load_archive()["tasks"]["old"] == before["tasks"]["old"]
    coord.Watcher().notify("old", "k1", "ready_for_review", "long settled")
    assert coord.unread_inbox() == []  # an archived task's old notification does not come back as unread
    assert coord.main(["show", "old"]) == 1
    assert "coord archive --restore old" in capsys.readouterr().err
    assert coord.main(["task", "add", "--id", "old", "--title", "again", "--repo", "r"]) == 1
    assert "archived task" in capsys.readouterr().err
    run(coord, "status", "--all")  # other commands simply see what is left
    assert coord.main(["archive", "--restore", "nope"]) == 1
    run(coord, "archive", "--restore", "all")
    assert coord.load_registry() == before and coord.load_archive()["tasks"] == {}  # rollback is exact
    both = {"version": 1, "tasks": {"old": before["tasks"]["old"]}}
    coord.atomic_write(coord.HOME / "registry-archive.json", json.dumps(both))
    run(coord, "archive", "--restore", "old", "old")  # in both files after an interrupted run: nothing is lost
    assert coord.load_registry() == before and coord.load_archive()["tasks"] == {}
    other = {"version": 1, "tasks": {"old": {**before["tasks"]["old"], "title": "an older task with this id"}}}
    coord.atomic_write(coord.HOME / "registry-archive.json", json.dumps(other))
    assert coord.main(["archive", "--restore", "old"]) == 1  # a different record: refused, and kept in the archive
    assert "different task with id old" in capsys.readouterr().err
    assert coord.load_registry() == before and coord.load_archive() == other
    run(coord, "show", "old", "--brief")


def test_workers_cannot_archive(coord, monkeypatch):
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["archive"]) == 1 and "Bash(coord archive *)" in coord.WORKER_DENY


def test_stream_record_with_a_lead_field_and_the_old_wake_flag_still_work(coord, capsys):
    make_stream(coord)
    path = coord.HOME / "streams" / "map" / "stream.json"
    rec = json.loads(path.read_text())
    rec["lead"] = {
        "session_id": "s",
        "pane": "w1:p4",
        "tab": "w1:t4",
        "status": "prompted",
    }  # written by an older coord
    path.write_text(json.dumps(rec))
    capsys.readouterr()
    run(coord, "stream", "list")
    run(coord, "stream", "show", "map")
    assert "map  repos=r" in capsys.readouterr().out
    run(coord, "inbox", "--actionable", "--exclude-led")  # the flag older prompts pass is accepted and ignored
    assert "no unread notifications" in capsys.readouterr().out


def test_inbox_wait_reads_the_registry_only_when_the_unread_set_changes(coord, capsys, monkeypatch):
    done = add_running_task(coord, "done", pane="w1:p1")
    coord.Watcher().notify(done, "k1", "ready_for_review", "old news")
    run(coord, "set", done, "validated", "--evidence", "PASS", "--keep-open")
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    loads, real = [], coord.load_registry
    monkeypatch.setattr(coord, "load_registry", lambda: loads.append(1) or real())
    ticks = iter(range(100))
    monkeypatch.setattr(coord.time, "sleep", lambda s: next(ticks))
    clock = iter(range(0, 1000, 1))
    monkeypatch.setattr(coord.time, "time", lambda: next(clock))
    capsys.readouterr()
    run(coord, "inbox", "--wait", "--actionable", "--timeout", "20", "--batch", "0")
    assert "no notifications (timeout)" in capsys.readouterr().out
    assert len(loads) == 1  # one settled entry stays unread for many passes; the registry was read once


def test_cancel_closes_the_worker_so_the_task_can_be_archived(coord, monkeypatch, capsys):
    tid = finished_worker(coord, monkeypatch)
    run(coord, "cancel", tid, "--reason", "superseded")
    task = coord.load_registry()["tasks"][tid]
    assert task["state"] == "cancelled" and task["worker"]["status"] == "closed"
    assert coord.archivable(coord.load_registry(), 0) == [tid]
