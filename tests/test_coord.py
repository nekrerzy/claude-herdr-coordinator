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
    assert coord.main(["initiative", "add", "a/b", "--title", "t"]) == 1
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


def test_moved_repo_notes_resolve_and_resume_migrates(coord, monkeypatch, capsys):
    repo = make_repo(coord.tmp / "repo")
    kept = coord.tmp / "kept-notes" / "repo-notes" / "kept.md"
    kept.parent.mkdir(parents=True)
    kept.write_text("still here\n")
    old = coord.tmp / "old-clone" / "repo-notes" / "secret.md"  # pre-portable path; the file is gone
    (coord.HOME / "repo-notes").mkdir()
    (coord.HOME / "repo-notes" / "secret.md").write_text("rules\n")
    run(coord, "repo", "add", "r", str(repo), "--instructions", str(old), "--instructions", str(kept))
    run(coord, "task", "add", "--title", "x", "--repo", "r")
    reg = coord.load_registry()
    brief = coord.render_brief(reg, reg["tasks"]["t001-x"], coord.plan_repos(reg, reg["tasks"]["t001-x"], {}))
    assert str(coord.HOME / "repo-notes" / "secret.md") in brief and str(old) not in brief
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)  # do not start a real watcher
    run(coord, "resume")
    assert "r: instructions ->" in capsys.readouterr().out
    instructions = coord.load_registry()["repos"]["r"]["instructions"]
    assert instructions[-2:] == [str(coord.HOME / "repo-notes" / "secret.md"), str(kept)]
    run(coord, "resume")  # idempotent
    assert "instructions ->" not in capsys.readouterr().out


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
    assert policy.read_text() == '{"max_active_workers": 1}\n'
    other = fakehome / ".local" / "bin" / "coord-coordinator"
    other.unlink()
    other.symlink_to(tmp_path / "another-clone")
    out = install(tmp_path, "--no-sync")
    assert out.returncode == 1 and "pass --force" in out.stderr
    assert install(tmp_path, "--no-sync", "--force").returncode == 0
    out = install(tmp_path, "--uninstall")
    assert out.returncode == 0 and not link.exists() and not other.is_symlink()
    assert policy.exists()  # state is never removed


def test_installer_refuses_missing_prerequisite(tmp_path):
    (tmp_path / "fakehome").mkdir()
    fakebin = make_fakebin(tmp_path / "fakebin", claude=None)
    env = install_env(tmp_path)
    env["PATH"] = f"{fakebin}:" + ":".join(
        d for d in os.environ["PATH"].split(":") if not (Path(d) / "claude").exists()
    )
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


def test_escalate_climbs_the_ladder(coord, capsys):
    run(coord, "repo", "add", "r", str(make_repo(coord.tmp / "repo")))
    run(coord, "task", "add", "--title", "hard", "--repo", "r", "--tier", "complex")
    run(coord, "task", "add", "--title", "easy", "--repo", "r")

    def escalate(*extra):
        run(coord, "escalate", *extra, "--question", "why?")
        reg = coord.load_registry()
        child = reg["tasks"][f"t{reg['seq']:03d}-esc-" + reg["tasks"][extra[0]]["title"]]
        return child["model"], child["effort"], child["model_source"]

    assert escalate("t001-hard") == ("claude-opus-5-5", "xhigh", "ladder:complex/xhigh")
    assert escalate("t001-hard") == ("claude-fable-5-2", "high", "ladder:exceptional/high")
    assert escalate("t001-hard") == ("claude-fable-5-2", "high", "ladder:exceptional/high")  # top rung
    assert escalate("t002-easy") == ("claude-opus-5-5", "high", "ladder:complex/high")  # routine parent
    assert escalate("t002-easy", "--tier", "exceptional") == ("claude-fable-5-2", "high", "tier:exceptional")
    assert escalate("t002-easy", "--effort", "max") == ("claude-fable-5-2", "max", "override")
    assert "-> claude-fable-5-2/max" in capsys.readouterr().out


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
    assert (rec["name"], rec["repos"], rec["description"], rec["lead"]) == ("map", ["r"], "the map project", None)
    headings = [ln for ln in (d / "ledger.md").read_text().splitlines() if ln.startswith("## ")]
    assert headings == ["## Next", "## State", "## Decisions", "## Facts", "## Log"]
    before = (d / "ledger.md").read_text()
    assert coord.main(["stream", "add", "map", "--repo", "r"]) == 1  # exists, also with identical args
    assert coord.main(["stream", "add", "map", "--repo", "r", "--description", "the map project"]) == 1
    assert (d / "ledger.md").read_text() == before
    for bad in ("Map", "1map", "has_underscore", "m" * 28):  # lead-<name> must fit Herdr's 32-char agent names
        assert coord.main(["stream", "add", bad, "--repo", "r"]) == 1
    assert coord.main(["stream", "add", "other", "--repo", "nope"]) == 1
    assert not (coord.HOME / "streams" / "other").exists()
    run(coord, "stream", "add", "m" * 27, "--repo", "r")  # max length is fine
    assert len(coord.lead_name("m" * 27)) == 32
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
    assert lines[0] == f"map  repos=r  updated={today}  todos=1  tasks=1  lead=none  next: ship it"
    assert lines[1].startswith("quiet  repos=r") and lines[1].endswith("todos=0  tasks=0  lead=none  next: -")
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


# ------------------------------------------------------------- stream leads


def herdr_calls(coord):
    path = Path(os.environ["FAKE_HERDR_STATE"] + ".calls")
    calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    path.unlink(missing_ok=True)
    return [c for c in calls if c[:2] not in (["agent", "list"], ["pane", "get"])]


def lead_rec(coord, name="map"):
    return json.loads((coord.HOME / "streams" / name / "stream.json").read_text())["lead"]


@pytest.fixture
def leads(coord, monkeypatch):
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    make_stream(coord)
    herdr_calls(coord)
    return coord


def start_argv(calls):
    start = next(c for c in calls if c[:2] == ["agent", "start"])
    return start, start[start.index("--") + 1 :]


def test_stream_open_fresh_builds_argv_and_records_lead(leads, capsys):
    coord = leads
    run(coord, "stream", "open", "map")
    calls = herdr_calls(coord)
    assert [c[:2] for c in calls] == [["tab", "create"], ["agent", "start"], ["agent", "prompt"]]
    tab = calls[0]
    d = coord.HOME / "streams" / "map"
    assert tab[tab.index("--label") + 1] == "lead-map" and tab[tab.index("--cwd") + 1] == str(d)
    envs = [tab[i + 1] for i, a in enumerate(tab) if a == "--env"]
    assert {"COORD_STREAM=map", f"COORD_HOME={coord.HOME}", "COORD_ROLE=lead"} <= set(envs)
    start, argv = start_argv(calls)
    assert start[2] == "lead-map" and start[start.index("--kind") + 1] == "claude"
    assert argv[argv.index("--name") + 1] == "lead-map"
    plugins = [argv[i + 1] for i, a in enumerate(argv) if a == "--plugin-dir"]
    assert plugins[0] == str(ROOT / "plugins" / "coord-lead")
    assert json.loads(argv[argv.index("--settings") + 1]) == {"crossSessionInbound": "accept"}
    assert argv[argv.index("--permission-mode") + 1] == "auto"
    assert (argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]) == ("claude-opus-5-5", "medium")
    assert "--resume" not in argv
    lead = lead_rec(coord)
    assert argv[argv.index("--session-id") + 1] == lead["session_id"]
    assert (lead["pane"], lead["tab"], lead["model"], lead["effort"]) == (
        start[start.index("--pane") + 1],
        start[start.index("--pane") + 1].replace(":p", ":t"),  # the fake numbers tab and pane alike
        "claude-opus-5-5",
        "medium",
    )
    assert lead["started"] and lead["status"] == "prompted"
    prompt = calls[2]
    assert prompt[2] == "lead-map" and "coord-lead:lead-protocol" in prompt[3] and "--wait" in prompt
    assert (d / "inbox.cursor").read_text() == "0"
    assert "fresh [prompted]" in capsys.readouterr().out


def test_stream_open_on_live_lead_is_a_noop(leads, capsys):
    coord = leads
    run(coord, "stream", "open", "map")
    lead = lead_rec(coord)
    herdr_calls(coord)
    coord.set_herdr([agent(lead["pane"], "idle", 1, session=lead["session_id"])])
    capsys.readouterr()
    run(coord, "stream", "open", "map", "--fresh")
    assert herdr_calls(coord) == [] and lead_rec(coord) == lead
    assert "already live" in capsys.readouterr().out
    run(coord, "stream", "list")
    assert "lead=live:lead-map" in capsys.readouterr().out
    run(coord, "stream", "show", "map")
    out = capsys.readouterr().out
    assert "## Lead\n\nlive:lead-map" in out and lead["session_id"] in out


def test_stream_open_resumes_recorded_session_with_overrides(leads, capsys):
    coord = leads
    run(coord, "stream", "open", "map")
    sid = lead_rec(coord)["session_id"]
    (coord.CLAUDE_PROJECTS / "p").mkdir(parents=True)
    (coord.CLAUDE_PROJECTS / "p" / f"{sid}.jsonl").write_text("{}\n")
    coord.set_herdr([], panes=[])  # the old lead is gone
    herdr_calls(coord)
    run(coord, "stream", "open", "map", "--model", "claude-sonnet-5-5", "--effort", "high")
    calls = herdr_calls(coord)
    _, argv = start_argv(calls)
    assert argv[argv.index("--resume") + 1] == sid and "--session-id" not in argv
    assert (argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]) == ("claude-sonnet-5-5", "high")
    assert "--plugin-dir" in argv  # plugins are passed again on resume
    assert "restarted you" in calls[-1][3]
    lead = lead_rec(coord)
    assert (lead["session_id"], lead["resumed"], lead["model"], lead["effort"]) == (
        sid,
        True,
        "claude-sonnet-5-5",
        "high",
    )
    coord.set_herdr([], panes=[])
    run(coord, "stream", "open", "map", "--fresh")
    _, argv = start_argv(herdr_calls(coord))
    new = lead_rec(coord)
    assert (
        "--resume" not in argv
        and new["session_id"] != sid
        and argv[argv.index("--session-id") + 1] == new["session_id"]
    )
    assert new["previous_sessions"] == [sid] and (new["model"], new["effort"]) == ("claude-opus-5-5", "medium")


def test_stream_open_reuses_session_id_without_transcript(leads):
    coord = leads
    run(coord, "stream", "open", "map")
    sid = lead_rec(coord)["session_id"]
    coord.set_herdr([], panes=[])
    herdr_calls(coord)
    run(coord, "stream", "open", "map")
    _, argv = start_argv(herdr_calls(coord))
    assert argv[argv.index("--session-id") + 1] == sid and "--resume" not in argv  # never produced a transcript


def test_stream_open_policy_lead_tier(leads, coord):
    coord.atomic_write(
        coord.HOME / "policy.json", json.dumps({"tiers": {"lead": {"model": "claude-fable-5-1", "effort": "high"}}})
    )
    run(coord, "stream", "open", "map")
    _, argv = start_argv(herdr_calls(coord))
    assert (argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]) == ("claude-fable-5-1", "high")
    assert coord.DEFAULT_POLICY["tiers"]["lead"] == {"model": "claude-opus-5-5", "effort": "medium"}
    assert coord.main(["stream", "open", "map", "--model", "gpt-5"]) == 1
    assert coord.main(["stream", "open", "nope"]) == 1


def test_stream_open_trust_dialog_adds_todo_then_kicks_once(leads, capsys):
    coord = leads
    coord.set_herdr(
        [], start_error="agent_not_ready", new_pane_agent="blocked", screen="Do you trust the files in this folder?"
    )
    capsys.readouterr()
    run(coord, "stream", "open", "map")  # exit 0 with a clear message
    out = capsys.readouterr().out
    assert "folder-trust dialog" in out and "todo #1" in out
    calls = herdr_calls(coord)
    assert [c[:2] for c in calls] == [["tab", "create"], ["agent", "start"], ["pane", "read"]]  # no kickoff typed
    [todo] = coord.open_todos()
    assert todo["stream"] == "map" and "folder-trust" in todo["text"] and "Herdr tab lead-map" in todo["text"]
    assert todo["cmd"] == "coord stream open map"
    lead = lead_rec(coord)
    assert lead["status"] == "start_error:agent_not_ready" and lead["detected"] and lead["trust_dialog"]
    assert not lead.get("prompted")
    coord.set_herdr([agent(lead["pane"], "blocked", 1, session=lead["session_id"])])
    run(coord, "stream", "open", "map")  # still at the dialog: nothing typed
    assert herdr_calls(coord) == [] and "startup dialog" in capsys.readouterr().out
    coord.set_herdr([agent(lead["pane"], "idle", 2, session=lead["session_id"])])  # the user answered it
    run(coord, "stream", "open", "map")
    calls = herdr_calls(coord)
    assert [c[:3] for c in calls] == [["agent", "prompt", "lead-map"]]
    assert lead_rec(coord)["status"] == "prompted"
    run(coord, "stream", "open", "map")
    assert herdr_calls(coord) == []  # the kickoff is sent exactly once


def test_stream_open_other_start_error_names_it_not_trust(leads, capsys):
    coord = leads
    coord.set_herdr([], start_error="timeout", new_pane_agent="unknown", screen="Loading...")
    capsys.readouterr()
    run(coord, "stream", "open", "map")
    out = capsys.readouterr().out
    assert "folder-trust" not in out and "timeout" in out and "not ready" in out
    [todo] = coord.open_todos()
    assert "folder-trust" not in todo["text"] and "timeout" in todo["text"] and "Herdr tab lead-map" in todo["text"]
    assert lead_rec(coord)["detected"] and not lead_rec(coord)["trust_dialog"]


def test_stream_open_without_agent_leaves_tab_for_inspection(leads, capsys):
    coord = leads
    coord.set_herdr([], start_error="agent_not_detected", screen="bash: claude: command not found")
    capsys.readouterr()
    run(coord, "stream", "open", "map")
    out = capsys.readouterr().out
    assert "no Claude agent was detected" in out and "left for you to inspect" in out and "folder-trust" not in out
    [todo] = coord.open_todos()
    assert "agent_not_detected" in todo["text"] and "Herdr tab lead-map" in todo["text"]
    assert todo["cmd"] == "coord stream close map && coord stream open map"
    lead = lead_rec(coord)
    assert not lead["detected"] and lead["status"] == "start_error:agent_not_detected"
    herdr_calls(coord)
    coord.set_herdr([], panes=[lead["pane"]], start_error="agent_not_detected")  # the tab is still there
    assert coord.main(["stream", "open", "map"]) == 1  # not silently closed and restarted
    assert "left for you to inspect" in capsys.readouterr().err
    assert coord.main(["stream", "open", "map", "--fresh"]) == 1
    assert herdr_calls(coord) == [] and lead_rec(coord) == lead
    coord.set_herdr([], panes=[lead["pane"]])
    run(coord, "stream", "close", "map")  # the user is done inspecting
    assert ["tab", "close", lead["tab"]] in herdr_calls(coord)
    run(coord, "stream", "open", "map")
    calls = herdr_calls(coord)
    assert [c[:2] for c in calls] == [["tab", "create"], ["agent", "start"], ["agent", "prompt"]]
    assert lead_rec(coord)["session_id"] == lead["session_id"]  # never produced a transcript: same id


def test_stream_close_keeps_session_for_resume(leads, capsys):
    coord = leads
    run(coord, "stream", "open", "map")
    lead = lead_rec(coord)
    coord.set_herdr([agent(lead["pane"], "working", 1, session=lead["session_id"])])
    assert coord.main(["stream", "close", "map"]) == 1  # working: needs --force
    coord.set_herdr([], panes=[lead["pane"]])  # claude exited; the tab is still open
    herdr_calls(coord)
    run(coord, "stream", "close", "map")
    assert ["tab", "close", lead["tab"]] in herdr_calls(coord)
    closed = lead_rec(coord)
    assert closed["session_id"] == lead["session_id"] and closed["status"] == "closed" and closed["pane"] is None
    capsys.readouterr()
    run(coord, "stream", "list")
    assert "lead=closed:lead-map" in capsys.readouterr().out
    assert coord.main(["stream", "close", "map"]) == 1  # already closed


def test_stream_answers_prints_verbatim(leads, capsys):
    coord = leads
    capsys.readouterr()
    run(coord, "stream", "answers", "map")
    assert "no answers" in capsys.readouterr().out
    path = coord.HOME / "streams" / "map" / "answers.jsonl"
    texts = ["first answer", "## Status\n\n- `x` is *3*\n  indented\ttab  \n\nend", "third"]
    for i, t in enumerate(texts):
        coord.append_line(path, {"ts": f"2026-11-02T10:0{i}:00", "session_id": "s", "text": t})
    with open(path, "a") as fh:
        fh.write("not json\n")
    run(coord, "stream", "answers", "map")
    assert capsys.readouterr().out == "--- 2026-11-02T10:02:00 session s\nthird\n"
    run(coord, "stream", "answers", "map", "--last", "2")
    out = capsys.readouterr().out
    assert out == f"--- 2026-11-02T10:01:00 session s\n{texts[1]}\n--- 2026-11-02T10:02:00 session s\nthird\n"
    assert coord.main(["stream", "answers", "nope"]) == 1


def test_inbox_stream_and_exclude_led_keep_separate_cursors(leads, capsys, monkeypatch):
    coord = leads
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    make_stream(coord, "bap")
    for tid, stream in (("t-map", "map"), ("t-bap", "bap"), ("t-free", None)):
        run(coord, "task", "add", "--title", tid, "--repo", "r", "--id", tid, *(["--stream", stream] if stream else []))
    with coord.edit_stream("bap") as rec:
        rec["lead"] = {"session_id": "lb", "pane": "w1:p50", "tab": "w1:t50"}
    coord.set_herdr([agent("w1:p50", "idle", 1, session="lb")])  # bap has a live lead; map has none
    for tid in ("t-map", "t-bap", "t-free"):
        notify(coord, "ready_for_review", task=tid)
    notify(coord, "running", task="t-bap")
    capsys.readouterr()
    run(coord, "inbox", "--wait", "--actionable", "--exclude-led", "--batch", "0")
    out = capsys.readouterr().out
    assert "[t-map]" in out and "[t-free]" in out and "[t-bap]" not in out
    assert coord.inbox_cursor() == 3 and "+1 entries of other kinds or consumers" in out
    bap_cursor = coord.HOME / "streams" / "bap" / "inbox.cursor"
    run(coord, "inbox", "--wait", "--actionable", "--stream", "bap", "--batch", "0")
    out = capsys.readouterr().out
    assert "[t-bap] ready_for_review" in out and "[t-map]" not in out and "running" not in out
    assert coord.inbox_cursor(bap_cursor) == 2 and coord.inbox_cursor() == 3  # neither consumes the other's
    run(coord, "inbox", "--stream", "map")
    assert "[t-map]" in capsys.readouterr().out  # map's own cursor still had it
    assert coord.inbox_cursor(coord.HOME / "streams" / "map" / "inbox.cursor") == 1
    run(coord, "inbox", "--stream", "bap")
    assert "[t-bap] running" in capsys.readouterr().out
    coord.set_herdr([], panes=[])  # bap's lead is gone: the coordinator takes its events again
    notify(coord, "failed", task="t-bap")
    run(coord, "inbox", "--wait", "--actionable", "--exclude-led", "--batch", "0")
    assert "[t-bap] failed" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        coord.main(["inbox", "--stream", "map", "--exclude-led"])
    assert coord.main(["inbox", "--stream", "nope"]) == 1


def test_workers_cannot_open_or_close_leads(leads, monkeypatch):
    coord = leads
    assert "Bash(coord stream open *)" in coord.WORKER_DENY and "Bash(coord stream close *)" in coord.WORKER_DENY
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["stream", "open", "map"]) == 1 and coord.main(["stream", "close", "map"]) == 1
    assert herdr_calls(coord) == []
    monkeypatch.setenv("COORD_ROLE", "lead")
    assert coord.main(["coordinator"]) == 1  # a lead never re-registers the coordinator


# ------------------------------------------------------- coord-lead Stop hook

HOOK = ROOT / "plugins" / "coord-lead" / "hooks" / "record_answer.py"


def run_hook(tmp_path, stdin, stream="map"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COORD_")}
    env["COORD_HOME"] = str(tmp_path / "home")
    if stream is not None:
        env["COORD_STREAM"] = stream
    return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)


def test_stop_hook_appends_json_lines_and_caps_size(tmp_path):
    d = tmp_path / "home" / "streams" / "map"
    d.mkdir(parents=True)
    (d / "stream.json").write_text('{"name": "map"}')
    event = {"session_id": "s-1", "transcript_path": "/x.jsonl", "last_assistant_message": 'line 1\n"quoted" ✓'}
    assert run_hook(tmp_path, json.dumps(event)).returncode == 0
    big = {"session_id": "s-1", "last_assistant_message": "é" * 150_000}  # 300 KB of UTF-8
    assert run_hook(tmp_path, json.dumps(big)).returncode == 0
    lines = (d / "answers.jsonl").read_text().splitlines()
    first, second = (json.loads(x) for x in lines)
    assert first["text"] == 'line 1\n"quoted" ✓' and first["session_id"] == "s-1" and first["ts"]
    assert "truncated" not in first
    assert second["truncated"] is True and len(second["text"].encode()) <= 200 * 1024
    assert second["text"] == "é" * (200 * 1024 // 2)


def test_stop_hook_never_fails_the_turn(tmp_path):
    d = tmp_path / "home" / "streams" / "map"
    d.mkdir(parents=True)
    (d / "stream.json").write_text('{"name": "map"}')
    good = json.dumps({"session_id": "s", "last_assistant_message": "hi"})
    for stdin, stream in (
        ("not json", "map"),
        ("[1, 2]", "map"),
        (json.dumps({"session_id": "s"}), "map"),  # no message
        (good, None),  # COORD_STREAM unset
        (good, ""),
        (good, "../escape"),
        (good, "other"),  # no such stream: nothing is created
    ):
        out = run_hook(tmp_path, stdin, stream)
        assert out.returncode == 0 and out.stdout == ""
    assert not (d / "answers.jsonl").exists()
    assert not (tmp_path / "home" / "streams" / "other").exists() and not (tmp_path / "home" / "escape").exists()
    (d / "answers.jsonl").mkdir()  # unwritable target
    assert run_hook(tmp_path, good).returncode == 0


def test_coord_lead_plugin_layout():
    plugin = ROOT / "plugins" / "coord-lead"
    assert json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["name"] == "coord-lead"
    hooks = json.loads((plugin / "hooks" / "hooks.json").read_text())["hooks"]["Stop"][0]["hooks"][0]
    assert hooks["type"] == "command" and "record_answer.py" in hooks["command"]
    skill = (plugin / "skills" / "lead-protocol" / "SKILL.md").read_text()
    assert skill.startswith("---\nname: lead-protocol\n")
    assert "coord inbox --wait --actionable --stream $COORD_STREAM" in skill and "lead-rules.md" in skill


# ------------------------------------------------------------------- board


def board_task(coord, tid, state, stream=None, live=None, age_h=1, headline=None):
    """Insert a task straight into the registry; `live` is the Herdr agent status of its pane (None: no agent)."""
    ts = datetime.fromtimestamp(time.time() - age_h * 3600, UTC).isoformat()
    pane = f"w1:{tid}"
    task = {
        "id": tid, "title": f"title {tid}", "model": "claude-sonnet-5-5", "effort": "medium", "state": state,
        "stream": stream, "updated": ts, "repos": [], "worker": {"pane_id": pane, "session_id": f"s-{tid}"},
    }  # fmt: skip
    with coord.registry_edit() as reg:
        reg["tasks"][tid] = task
    if headline:
        d = coord.task_dir(tid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text(json.dumps({"state": state, "headline": headline, "ts": ts, "seq": 1}))
    return pane, live


def board_fixture(coord):
    specs = [
        ("t-run", "running", "map", "working", 1),
        ("t-blk", "blocked", "map", "blocked", 1),
        ("t-rev", "ready_for_review", "other", "idle", 1),
        ("t-new", "validated", "map", None, 2),
        ("t-old", "validated", "map", None, 72),
        ("t-idle", "running", "other", "idle", 1),
        ("t-exit", "running", "other", None, 1),
    ]
    agents = []
    for tid, state, stream, live, age in specs:
        pane, live = board_task(coord, tid, state, stream, live, age, headline=f"headline {tid}")
        if live:
            agents.append(agent(pane, live, 1, session=f"s-{tid}"))
    coord.set_herdr(agents, panes=[f"w1:{t[0]}" for t in specs])
    make_stream(coord, "map")
    make_stream(coord, "other")
    with coord.edit_stream("map") as rec:
        rec["lead"] = {"session_id": "ls", "pane": "w1:lead", "tab": "w1:lt", "model": "claude-opus-5-5",
                       "effort": "medium", "started": coord.now_iso(), "status": "kicked"}  # fmt: skip
    coord.add_todos("t-blk", [("answer the dialog", None, None), ("second thing", None, None)], "t", "map")


def board_out(coord, capsys, *argv):
    capsys.readouterr()
    run(coord, "board", "--once", *argv)
    return capsys.readouterr().out


def column(out, name):
    """Lines of one column in a stacked (narrow) frame."""
    lines = out.splitlines()
    start = next(i for i, ln in enumerate(lines) if f" {name} (" in ln)
    end = next((i for i in range(start + 1, len(lines)) if lines[i] and not lines[i].startswith(" ")), len(lines))
    return "\n".join(lines[start:end])


def test_board_columns_from_fixture_state(coord, capsys):
    board_fixture(coord)
    out = board_out(coord, capsys, "--width", "80")
    assert "Needs you (2)" in out and "Working (1)" in out and "Review (1)" in out and "Idle (2)" in out
    needs, working = column(out, "Needs you"), column(out, "Working")
    assert "t-blk" in needs and "[blocked_dialog]" in needs and "2 todos #1,#2: answer the dialog" in needs
    assert "t-run" in working and "headline t-run" in working and "sonnet-5-5/medium" in working
    assert "seen 1h ago" in working
    assert "t-rev" in column(out, "Review")
    done = column(out, "Done")
    assert "t-new" in done and "t-old" not in done
    idle = column(out, "Idle")
    assert "lead-map" not in idle  # the lead has a running task
    assert "[✗ exited" in idle and "[? idle_no_report" in idle and "t-exit" in idle and "t-idle" in idle
    head = out.splitlines()[0]
    assert "watcher STOPPED" in head and "2 open todos" in head and "agents across" in head


def test_board_is_read_only(coord, capsys):
    board_fixture(coord)
    files = [coord.HOME / "registry.json", coord.HOME / "todo.jsonl", coord.HOME / "streams" / "map" / "stream.json"]
    before = [p.read_bytes() for p in files]
    board_out(coord, capsys)
    assert [p.read_bytes() for p in files] == before
    calls = Path(os.environ["FAKE_HERDR_STATE"] + ".calls").read_text()
    assert all(json.loads(ln)[:2] in (["agent", "list"], ["pane", "get"]) for ln in calls.splitlines())


def test_board_stream_filter(coord, capsys):
    board_fixture(coord)
    out = board_out(coord, capsys, "--stream", "other", "--width", "80")
    assert "t-rev" in out and "t-idle" in out and "t-run" not in out and "t-blk" not in out
    assert "stream other" in out.splitlines()[0]
    assert coord.main(["board", "--once", "--stream", "nope"]) == 1


def test_board_done_window_and_all(coord, capsys):
    board_fixture(coord)
    assert "t-old" not in board_out(coord, capsys, "--width", "80")
    out = board_out(coord, capsys, "--all", "--width", "80")
    assert "t-old" in column(out, "Done") and "Done (2)" in out and "done: all" in out


def test_board_lead_columns(coord, capsys):
    board_fixture(coord)
    coord.set_herdr([agent("w1:lead", "idle", 1, session="ls")], panes=["w1:lead"])
    with coord.registry_edit() as reg:
        for t in reg["tasks"].values():
            t["state"] = "validated"
    out = board_out(coord, capsys, "--width", "80")
    idle = column(out, "Idle")
    assert "map lead-map" in idle and "opus-5-5/medium" in idle
    with coord.edit_stream("map") as rec:
        rec["lead"]["status"] = "start_error:timeout"
    needs = column(board_out(coord, capsys, "--width", "80"), "Needs you")
    assert "lead-map" in needs and "lead startup blocked" in needs


def test_board_stacks_when_narrow_and_columns_when_wide(coord, capsys):
    board_fixture(coord)
    narrow = board_out(coord, capsys, "--width", "99")
    assert all(f"{coord.BOARD_SYMBOLS[c]} {c} (" in narrow for c in coord.BOARD_COLUMNS)
    assert not any("Working (" in ln and "Review (" in ln for ln in narrow.splitlines())
    wide = board_out(coord, capsys, "--width", "100")
    titles = next(ln for ln in wide.splitlines() if "Needs you (" in ln)
    assert all(c in titles for c in coord.BOARD_COLUMNS)
    assert all(len(ln) <= 100 for ln in wide.splitlines())


def test_board_empty_state(coord, capsys):
    out = board_out(coord, capsys, "--width", "80")
    assert "0 agents across 0 streams" in out and "nothing on the board yet" in out
    assert all(f"{c} (0)" in out for c in coord.BOARD_COLUMNS)
    assert "q quit" in out


def board_calls():
    return [json.loads(ln) for ln in Path(os.environ["FAKE_HERDR_STATE"] + ".calls").read_text().splitlines()]


def test_board_pane_opens_once(coord, capsys, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    capsys.readouterr()
    run(coord, "board", "--pane")
    assert "board opened" in capsys.readouterr().out
    calls = board_calls()
    create = next(c for c in calls if c[:2] == ["tab", "create"])
    assert "board" in create and "--no-focus" in create
    assert next(c for c in calls if c[:2] == ["pane", "run"])[-1].endswith("coord board")
    pane = coord.load_registry()["board_tab"]["pane"]
    coord.set_herdr([], panes=[pane])
    run(coord, "board", "--pane")
    assert "already open" in capsys.readouterr().out
    assert sum(1 for c in board_calls() if c[:2] == ["tab", "create"]) == 1  # captured after the second run


def test_board_pane_reuses_a_labelled_tab(coord, capsys, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    coord.set_herdr([], tabs=[{"tab_id": "w1:t7", "label": "other"}, {"tab_id": "w1:t9", "label": "board"}])
    capsys.readouterr()
    run(coord, "board", "--pane")
    assert "already open: tab w1:t9" in capsys.readouterr().out
    assert not any(c[:2] == ["tab", "create"] for c in board_calls())


def test_board_uses_unsynced_report_state(coord, capsys):
    pane, _ = board_task(coord, "t-rep", "running", "map", headline="done, review me")
    with coord.registry_edit() as reg:
        reg["tasks"]["t-rep"]["synced_report_seq"] = 0
    (coord.task_dir("t-rep") / "status.json").write_text(
        json.dumps({"state": "ready_for_review", "headline": "done, review me", "ts": coord.now_iso(), "seq": 3})
    )
    coord.set_herdr([agent(pane, "idle", 1, session="s-t-rep")], panes=[pane])
    before = (coord.HOME / "registry.json").read_bytes()
    out = board_out(coord, capsys, "--width", "80")
    assert "t-rep" in column(out, "Review") and "idle_no_report" not in out
    assert (coord.HOME / "registry.json").read_bytes() == before  # no write
    with coord.registry_edit() as reg:
        reg["tasks"]["t-rep"]["synced_report_seq"] = 3  # already synced: the registry state (running) stands
    assert "idle_no_report" in column(board_out(coord, capsys, "--width", "80"), "Idle")


def test_board_header_counts(coord, capsys):
    board_fixture(coord)
    out = board_out(coord, capsys, "--width", "80")
    assert "across 2 streams" in out.splitlines()[0]
    out = board_out(coord, capsys, "--stream", "other", "--width", "80")
    assert "0 open todos" in out.splitlines()[0] and "across 1 stream " in out.splitlines()[0]
    coord.set_herdr([agent("w1:t-run", "working", 1, session="s-t-run")], panes=["w1:t-run"])
    assert "1 agent across" in board_out(coord, capsys, "--stream", "map").splitlines()[0]


def test_board_sorts_newest_first_and_caps_columns(coord, capsys):
    for i in range(11):
        board_task(coord, f"r{i:02d}", "ready_for_review", "map", age_h=i + 1)
    coord.set_herdr([], panes=[])
    make_stream(coord, "map")
    out = board_out(coord, capsys, "--width", "80")
    review = column(out, "Review")
    assert "Review (11)" in review and review.index("r00") < review.index("r07")
    assert "r08" not in review and "+3 more (coord status" in review
    full = column(board_out(coord, capsys, "--all", "--width", "80"), "Review")
    assert "r10" in full and "more" not in full
    wide = board_out(coord, capsys, "--width", "120")
    assert "+3 more" in wide and "r08" not in wide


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

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))
    monkeypatch.setattr(coord, "watcher_pid", lambda: 4242)
    with coord.locked(coord.HOME / "inbox.wait.lock"):  # a wait is armed
        assert hook(coord, monkeypatch, "session-start", {"session_id": "c-1", "source": "resume"}) == 0
    out = capsys.readouterr().out
    assert "read that file now" not in out and "watcher: running (pid 4242)" in out and "wake-up: armed" in out
    assert started == ["start"]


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
        ("a", ADD_DIR_SCREEN, f"runs `claude` once in {coord.HOME / 'tasks'}"),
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
    assert coord.main(["show", "old"]) == 1
    assert "coord archive --restore old" in capsys.readouterr().err
    assert coord.main(["task", "add", "--id", "old", "--title", "again", "--repo", "r"]) == 1
    assert "archived task" in capsys.readouterr().err
    run(coord, "status", "--all")  # commands of this and of the installed version only see what is left
    assert coord.main(["archive", "--restore", "nope"]) == 1
    run(coord, "archive", "--restore", "all")
    assert coord.load_registry() == before and coord.load_archive()["tasks"] == {}  # rollback is exact
    run(coord, "show", "old", "--brief")


def test_workers_cannot_archive(coord, monkeypatch):
    monkeypatch.setenv("COORD_ROLE", "worker")
    assert coord.main(["archive"]) == 1 and "Bash(coord archive *)" in coord.WORKER_DENY
