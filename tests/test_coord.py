"""Tests for bin/coord using a fake herdr binary (no model calls, no live Herdr)."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

FAKE_HERDR = r"""#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_HERDR_STATE"]))
args = sys.argv[1:]
def err(code):
    print(json.dumps({"error": {"code": code, "message": code}}), file=sys.stderr); sys.exit(1)
if args[:2] == ["agent", "list"]:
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

    def set_herdr(agents, panes=None):
        state.write_text(json.dumps({"agents": agents, "panes": panes or [a["pane_id"] for a in agents]}))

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
        "model": "claude-fable-5-1",
        "effort": "high",
        "source": "tier:exceptional",
    }
    with pytest.raises(coord.CoordError):
        coord.resolve_model(policy, "routine", None, "ultra")
    with pytest.raises(coord.CoordError):
        coord.resolve_model(policy, "routine", "gpt-5", None)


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
    assert cmd[cmd.index("--model") + 1] == "claude-fable-5-1"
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
    assert cmd[cmd.index("--plugin-dir") + 1] == str(ROOT / "plugins" / "coord-ui")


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
    assert lines[lines.index("--plugin-dir") + 1] == str(ROOT / "plugins" / "coord-ui")
    assert lines[-1] == "--continue"


def make_fakebin(path: Path, claude="2.1.302 (Claude Code)", herdr="herdr 0.9.1", uv="uv 0.12.5") -> Path:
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
    assert "FAIL  claude" in out and "older than 2.1.300" in out and "FAIL  policy tier routine" in out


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
    assert json.loads(policy.read_text())["max_active_workers"] == 3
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
    assert coord.context_window("claude-haiku-5-5") == 200_000
    monkeypatch.setenv("COORD_CONTEXT_WINDOW", "500000")
    assert coord.context_window("claude-opus-5-5") == 500_000
