"""`--engine agy`: read-only research tasks run by Gemini through agy, interactive in a Herdr tab.

A fake `agy` on PATH stands in for the real CLI: it writes the conversation record agy 1.5.21 keeps
(brain/<id>/.system_generated/logs/transcript.jsonl, with `<base>-<effort>` as the model) and, like a worker,
writes result.md and runs the real `coord report`. The fake Herdr runs it when coord prompts the agy pane.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_coord import ROOT, agent, coord, herdr_calls, inbox, make_repo, run  # noqa: F401 - `coord` is the fixture

FAKE_AGY = r"""#!PYTHON
import json, os, subprocess, sys, uuid
args = sys.argv[1:]
with open(os.environ["FAKE_AGY_LOG"], "a") as fh:
    fh.write(json.dumps({"args": args, "cwd": os.getcwd(), "role": os.environ.get("COORD_ROLE"),
                         "task": os.environ.get("COORD_TASK_ID")}) + "\n")
model, effort = args[args.index("--model") + 1], args[args.index("--effort") + 1]
text = args[args.index("--print") + 1]
conv = args[args.index("--conversation") + 1] if "--conversation" in args else str(uuid.uuid4())
logs = os.path.join(os.environ["COORD_AGY_DIR"], "brain", conv, ".system_generated", "logs")
os.makedirs(logs, exist_ok=True)
with open(os.path.join(logs, "transcript.jsonl"), "a") as fh:
    fh.write(json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\n/plan " + text}) + "\n")
    fh.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE",
                         "model": os.environ.get("FAKE_AGY_OBSERVED") or f"{model}-{effort}",
                         "input_tokens": 1200, "cache_read_tokens": 800, "output_tokens": 90}) + "\n")
if os.environ.get("FAKE_AGY_MODE", "report") == "report":
    with open("result.md", "w") as fh:
        fh.write("# Result\nThe repo has one file, a.txt.\n")
    subprocess.run(["coord", "report", "--state", "ready_for_review", "--headline", "a.txt is the only file"],
                   check=True)
"""


@pytest.fixture
def agy(coord, monkeypatch):  # noqa: F811
    """A registered repo `r`, a fake agy and coord on PATH, agy records in tmp, and a Herdr that runs agy panes."""
    bin_dir = coord.tmp / "agybin"
    bin_dir.mkdir()
    (bin_dir / "agy").write_text(FAKE_AGY.replace("PYTHON", sys.executable, 1))
    (bin_dir / "agy").chmod(0o755)
    (bin_dir / "coord").symlink_to(ROOT / "bin" / "coord")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("COORD_AGY_DIR", str(coord.tmp / "agy-home"))
    monkeypatch.setattr(coord, "AGY_DIR", coord.tmp / "agy-home")
    monkeypatch.setenv("FAKE_AGY_LOG", str(coord.tmp / "agy-calls.jsonl"))
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    repo = make_repo(coord.tmp / "repo")
    run(coord, "repo", "add", "r", str(repo))
    coord.repo = repo
    tabs: dict[str, dict] = {}
    started: dict[str, list[str]] = {}
    real = coord.herdr

    def herdr(*args, **kw):
        argv = [str(a) for a in args]
        if argv[:2] == ["agent", "start"] and argv[argv.index("--kind") + 1] == "agy":
            started[argv[argv.index("--pane") + 1]] = argv[argv.index("--") + 1 :]
        if argv[:2] == ["agent", "prompt"] and argv[2] in started:  # the agy session takes the prompt
            tab = tabs[argv[2]]
            subprocess.run(["agy", *started[argv[2]], "--print", argv[3]], cwd=tab["cwd"], env=tab["env"], check=True)
        out = real(*args, **kw)
        if argv[:2] == ["tab", "create"]:
            env = dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "--env")
            tabs[out["result"]["root_pane"]["pane_id"]] = {
                "cwd": argv[argv.index("--cwd") + 1],
                "env": {**os.environ, **env},
            }
        return out

    monkeypatch.setattr(coord, "herdr", herdr)
    coord.started = started
    return coord


def agy_calls(mod) -> list[dict]:
    path = mod.tmp / "agy-calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def add(mod, *extra, tid="rs"):
    run(mod, "task", "add", "--id", tid, "--title", "list the files", "--repo", "r", "--readonly", "--engine", "agy",
        *extra)  # fmt: skip
    return mod.load_registry()["tasks"][tid]


def dry_run(mod, capsys, tid="rs") -> dict:
    capsys.readouterr()
    run(mod, "launch", tid, "--dry-run")
    return json.loads(capsys.readouterr().out)


def launch(mod, tid="rs") -> dict:
    run(mod, "launch", tid)
    return mod.load_registry()["tasks"][tid]


# ------------------------------------------------------------------ engine flag


def test_engine_agy_needs_readonly_and_no_permission_mode(agy, capsys):
    assert agy.main(["task", "add", "--title", "x", "--repo", "r", "--engine", "agy"]) == 1
    assert "--engine agy is for read-only research: add --readonly" in capsys.readouterr().err
    assert agy.main(["task", "add", "--title", "x", "--repo", "r", "--readonly", "--engine", "agy",
                     "--permission-mode", "plan"]) == 1  # fmt: skip
    assert "Claude Code setting" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # argparse choices
        agy.main(["task", "add", "--title", "x", "--repo", "r", "--engine", "codex"])
    assert agy.load_registry()["tasks"] == {}


def test_claude_stays_the_default_engine(agy):
    run(agy, "task", "add", "--id", "c1", "--title", "build", "--repo", "r")
    task = agy.load_registry()["tasks"]["c1"]
    assert task["engine"] == "claude" and task["model"] == "claude-sonnet-5-5"
    del task["engine"]  # a task added before engines existed
    assert agy.task_engine(task) == "claude"


@pytest.mark.parametrize(
    ("tier", "effort"), [("routine", "medium"), ("complex", "high"), ("exceptional", "xhigh")]
)  # fmt: skip
def test_agy_tiers_map_to_neon_efforts(agy, tier, effort):
    task = add(agy, "--tier", tier)
    assert (task["engine"], task["model"], task["effort"], task["model_source"]) == (
        "agy", "gemini-4-neon", effort, f"tier:{tier}"
    )  # fmt: skip
    assert all(r["mode"] == "read" for r in task["repos"])


def test_agy_model_overrides_are_checked(agy, capsys):
    assert add(agy, "--model", "gemini-4-neon-high", tid="a1")["effort"] == "high"  # agy's combined id
    assert add(agy, "--model", "gemini-4-carbon", "--effort", "low", tid="a2")["model"] == "gemini-4-carbon"
    for extra, err in (
        (["--model", "claude-opus-5-5"], "unknown agy model 'claude-opus-5-5'"),
        (["--model", "gemini-4-carbon", "--effort", "xhigh"], "takes effort low, medium, high, not 'xhigh'"),
        (["--model", "gemini-4-neon-high", "--effort", "low"], "already names effort high"),
        (["--effort", "max"], "not 'max'"),
    ):
        assert agy.main(["task", "add", "--title", "y", "--repo", "r", "--readonly", "--engine", "agy", *extra]) == 1
        assert err in capsys.readouterr().err
    run(agy, "task", "set", "a2", "--tier", "exceptional")  # a tier change keeps the engine's own tiers
    assert agy.load_registry()["tasks"]["a2"]["model"] == "gemini-4-neon"
    assert agy.load_registry()["tasks"]["a2"]["effort"] == "xhigh"


# ------------------------------------------------------------------ launch


@pytest.mark.parametrize(("tier", "effort"), [("routine", "medium"), ("exceptional", "xhigh")])
def test_launch_command_line(agy, capsys, tier, effort):
    add(agy, "--tier", tier)
    plan = dry_run(agy, capsys)
    cmd = plan["command"]
    assert cmd[0] == "agy" and plan["engine"] == "agy"
    assert cmd[cmd.index("--model") + 1] == "gemini-4-neon" and cmd[cmd.index("--effort") + 1] == effort
    assert cmd[cmd.index("--mode") + 1] == "plan" and "--sandbox" in cmd
    assert "--dangerously-skip-permissions" not in cmd and "-p" not in cmd and "--print" not in cmd
    settings = Path(cmd[cmd.index("--settings") + 1])
    task_dir = agy.task_dir("rs")
    assert plan["cwd"] == str(task_dir) and task_dir not in settings.parents  # the worker cannot edit its guardrails
    assert plan["env"]["COORD_ROLE"] == "worker" and plan["env"]["COORD_TASK_ID"] == "rs"
    assert plan["repos"][0]["path"] == str(task_dir / "repos" / "r")  # a clone, not the registered checkout
    assert plan["repos"][0]["clone_of"] == str(agy.repo)
    assert not settings.exists() and not (task_dir / "repos").exists() and not (task_dir / "AGENTS.md").exists()


def test_worker_settings_allow_only_coord_report_outside_the_sandbox(agy, capsys):
    add(agy)
    s = dry_run(agy, capsys)["settings"]
    assert s["enableTerminalSandbox"] is True and s["toolPermission"] == "proceed-in-sandbox"
    assert s["permissions"]["allow"] == [
        f"write_file({agy.task_dir('rs')})", "command(coord report)", "unsandboxed(coord report)"
    ]  # fmt: skip
    deny = s["permissions"]["deny"]
    for rule in ("command(git push)", "command(gh)", "command(aws)", "command(kubectl)", "command(curl)",
                 "command(herdr)", "command(claude)", "command(agy)", "command(coord launch)",
                 "command(coord prompt)", "command(coord set)", "unsandboxed(*)", "read_url(*)"):  # fmt: skip
        assert rule in deny, rule
    assert "command(coord)" not in deny  # would shadow the coord report allow
    assert s["trustedWorkspaces"] == [str(agy.task_dir("rs"))]  # the task folder only: never a repo or home
    assert f"write_file({agy.HOME / 'registry.json'})" in deny and f"write_file({agy.repo})" in deny
    review = agy.agy_settings([])  # the reviewer's settings are unchanged
    assert review["permissions"]["allow"] == [] and "command(coord)" in review["permissions"]["deny"]
    assert "trustedWorkspaces" not in review


def test_launch_writes_agents_md_and_clones_outside_the_repo(agy):
    add(agy)
    (agy.repo / "draft.txt").write_text("user's uncommitted work\n")
    before = subprocess.run(["git", "-C", str(agy.repo), "status", "--porcelain"], capture_output=True, text=True)
    task = launch(agy)
    d = agy.task_dir("rs")
    agents_md = (d / "AGENTS.md").read_text()
    assert agents_md == (d / "brief.md").read_text()
    assert "## Worker protocol" in agents_md and "## Running in agy (Gemini)" in agents_md
    assert f"`{d / 'repos' / 'r'}`" in agents_md and f"a scratch clone of `{agy.repo}` at commit" in agents_md
    clone = d / "repos" / "r"
    assert (clone / "a.txt").exists() and not (clone / "draft.txt").exists()
    assert subprocess.run(["git", "-C", str(clone), "remote"], capture_output=True, text=True).stdout == ""
    after = subprocess.run(["git", "-C", str(agy.repo), "status", "--porcelain"], capture_output=True, text=True)
    assert after.stdout == before.stdout  # nothing new in the user's repo
    assert not list(agy.repo.rglob("AGENTS.md"))
    assert task["worktrees"] == [] and json.loads(agy.agy_settings_path("rs").read_text())["permissions"]["allow"]
    start = next(c for c in herdr_calls(agy) if c[:2] == ["agent", "start"])
    assert start[start.index("--kind") + 1] == "agy"


# ------------------------------------------------------------------ report, watcher, verify


def test_report_flow_wakes_the_coordinator(agy, capsys):
    add(agy)
    task = launch(agy)
    worker = task["worker"]
    call = agy_calls(agy)[0]
    assert call["cwd"] == str(agy.task_dir("rs")) and (call["role"], call["task"]) == ("worker", "rs")
    assert "AGENTS.md in the current folder" in json.dumps(call["args"])
    conv = worker["session_id"]  # found in agy's records by the marker in the kickoff
    assert conv and (agy.AGY_DIR / "brain" / conv).is_dir() and worker["agy_marker"]
    assert task["state"] == "running" and worker["status"] == "prompted"
    status = json.loads((agy.task_dir("rs") / "status.json").read_text())
    assert status["state"] == "ready_for_review" and (agy.task_dir("rs") / "result.md").exists()
    agy.set_herdr([{**agent(worker["pane_id"], "idle", 2, session=""), "agent": "agy", "agent_session": None}])
    agy.Watcher().reconcile()
    entries = [(e["task"], e["kind"]) for e in inbox(agy)]
    assert entries == [("rs", "ready_for_review")]  # idle after a final report is not idle_no_report
    capsys.readouterr()
    run(agy, "verify", "rs")
    out = capsys.readouterr().out
    assert "requested gemini-4-neon/medium | observed gemini-4-neon/medium (gemini-4-neon-medium" in out
    assert f"conversation recorded={conv}" in out and out.rstrip().endswith("-> OK")
    run(agy, "show", "rs", "--brief")
    assert "observed gemini-4-neon/medium -> OK" in capsys.readouterr().out


def test_verify_mismatch_and_unverified(agy, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_OBSERVED", "gemini-4-neon-low")
    add(agy)
    launch(agy)
    capsys.readouterr()
    run(agy, "verify", "rs")
    assert "observed gemini-4-neon/low (gemini-4-neon-low" in capsys.readouterr().out
    obs = agy.observe_agy(agy.load_registry()["tasks"]["rs"]["worker"]["session_id"])
    assert obs["usage"] == {"input_tokens": 1200, "output_tokens": 90, "cache_read_tokens": 800}
    assert obs["context"]["tokens"] == 2000 and obs["turns"] == 1
    assert agy.verify_verdict(agy.load_registry()["tasks"]["rs"], obs) == "MISMATCH"
    assert agy.observe_agy("no-such-conversation")["model"] is None
    assert agy.verify_verdict({"model": "gemini-4-neon", "effort": "high"}, agy.observe_agy(None)).startswith(
        "UNVERIFIED"
    )


def test_idle_without_report_and_exit_are_seen_for_agy_panes(agy, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "silent")
    add(agy)
    pane = launch(agy)["worker"]["pane_id"]
    agy_agent = {**agent(pane, "working", 1), "agent": "agy", "agent_session": None}
    agy.set_herdr([agy_agent])
    agy.Watcher().reconcile()
    agy.set_herdr([{**agy_agent, "agent_status": "idle", "state_change_seq": 2}])
    agy.Watcher().reconcile()
    agy.set_herdr([], panes=[pane])  # agy quit, the shell is still there
    agy.Watcher().reconcile()
    assert [e["kind"] for e in inbox(agy)] == ["idle_no_report", "exited"]
    agy.set_herdr([{**agy_agent, "agent": "claude"}])  # another agent in the pane is not this worker
    assert agy.live_state(agy.load_registry()["tasks"]["rs"], agy.live_agents())[0] == "exited"


def test_relaunch_resumes_the_agy_conversation(agy, capsys):
    add(agy)
    conv = launch(agy)["worker"]["session_id"]
    agy.set_herdr([], panes=[])
    capsys.readouterr()
    run(agy, "relaunch", "rs", "--message", "also count the commits")
    second = agy_calls(agy)[-1]["args"]
    assert second[second.index("--conversation") + 1] == conv
    assert "also count the commits" in second[second.index("--print") + 1]
    task = agy.load_registry()["tasks"]["rs"]
    assert task["worker"]["session_id"] == conv and task["worker_history"][0]["session_id"] == conv


def test_cleanup_removes_the_clones(agy, capsys):
    add(agy)
    launch(agy)
    agy.set_herdr([], panes=[])
    run(agy, "set", "rs", "validated", "--evidence", "read result.md")
    run(agy, "cleanup", "rs", "--yes")
    assert not (agy.task_dir("rs") / "repos").exists() and (agy.task_dir("rs") / "result.md").exists()
