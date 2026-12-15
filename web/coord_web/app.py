"""The UI's operations, independent of HTTP: reads (state files, transcripts, Herdr) and actions (coord CLI,
Herdr input).

Every mutation goes through the coord CLI (it holds the locks) with COORD_PROJECT set to the project in view and
COORD_ROLE/COORD_TASK/COORD_HOME removed. The only files the UI writes are its audit log and, in the new-project
wizard, the Project facts lines of the new project's start-folder CLAUDE.md (the file `coord project add` creates
for the user to edit). Input reaches only coordinator and worker panes listed in some project's registry.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .audit import Audit, clip
from .herdr import ALLOWED_KEYS, Herdr, HerdrError, keys_for_option, parse_dialog, split_input
from .state import ID_RE, NAME_RE, TERMINAL, Store, read_json, ts_of
from .transcript import TranscriptReader, find_transcript, read_before

REPO_DIR = Path(__file__).resolve().parents[2]  # the coord toolkit checkout this UI ships in
MSG_MAX = 8000  # chars of one chat message
FACT_MAX = 500
PANE_RE = re.compile(r"^[A-Za-z0-9:_-]{1,64}$")
FACT_LINES = {  # wizard field -> the line `coord project add` writes into the start folder's CLAUDE.md
    "what": "- What the project is:",
    "prod": "- Environments, and which of them count as production:",
    "push": "- Who pushes, merges and deploys:",
}


class Refused(Exception):
    """An action the UI will not take (allowlist, validation, a dialog in the way): HTTP 4xx."""

    def __init__(self, msg: str, status: int = 400) -> None:
        super().__init__(msg)
        self.status = status


@dataclass
class Config:
    root: Path
    socket: str
    claude_projects: Path = field(default_factory=lambda: Path("~/.claude/projects").expanduser())
    coord_bin: str = ""
    coordinator_bin: str = ""
    git_bin: str = "git"
    herdr_bin: str = field(default_factory=lambda: os.environ.get("HERDR_BIN_PATH") or "herdr")
    audit_path: Path | None = None
    port: int = 24290

    def __post_init__(self) -> None:
        self.coord_bin = self.coord_bin or shutil.which("coord") or str(REPO_DIR / "bin" / "coord")
        self.coordinator_bin = (
            self.coordinator_bin or shutil.which("coord-coordinator") or str(REPO_DIR / "bin" / "coord-coordinator")
        )
        self.audit_path = self.audit_path or self.root / "web-audit.jsonl"


def display(argv: list[str], project: str | None = None) -> str:
    """The command line as the user would type it (shown before it runs, and in the audit log)."""
    prefix = f"COORD_PROJECT={project} " if project else ""
    return prefix + shlex.join(argv)


class App:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.store = Store(cfg.root)
        self.herdr = Herdr(cfg.socket)
        self.audit = Audit(cfg.audit_path)
        self._lock = threading.Lock()
        self._panes: tuple[float, dict | None, str | None] = (0.0, None, None)
        self._status_cache: dict[str, tuple[float, list]] = {}
        self._readers: dict[str, TranscriptReader] = {}

    # ------------------------------------------------------------ processes
    def coord_env(self, project: str | None) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in ("COORD_ROLE", "COORD_TASK", "COORD_HOME")}
        env["COORD_ROOT"] = str(self.cfg.root)
        if project:
            env["COORD_PROJECT"] = project
        else:
            env.pop("COORD_PROJECT", None)
        return env

    def coord(
        self, args: list[str], project: str | None, *, read: bool = False, timeout: float = 60
    ) -> subprocess.CompletedProcess:
        argv = [self.cfg.coord_bin, *args]
        shown = ["coord", *args]
        try:
            r = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self.coord_env(project),
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as e:
            self.audit.log("run", argv=shown, project=project, error=str(e))
            raise
        if read:
            self.audit.log_read(shown, project=project, exit=r.returncode)
        else:
            self.audit.log("run", argv=shown, project=project, exit=r.returncode, out=(r.stdout + r.stderr).strip())
        return r

    def run(self, argv: list[str], shown: list[str], *, env: dict | None = None, timeout: float = 60):
        """A non-coord command the wizard runs (git init, coord-coordinator); audited like the rest."""
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as e:
            self.audit.log("run", argv=shown, error=str(e))
            raise
        self.audit.log("run", argv=shown, exit=r.returncode, out=(r.stdout + r.stderr).strip())
        return r

    # ---------------------------------------------------------------- herdr
    def panes(self, max_age: float = 1.0) -> dict[str, dict] | None:
        """pane_id -> Herdr pane record, cached for a second; None when Herdr is unreachable."""
        with self._lock:
            at, panes, _ = self._panes
            if time.monotonic() - at < max_age:
                return panes
        try:
            panes, err = {p["pane_id"]: p for p in self.herdr.panes() if p.get("pane_id")}, None
        except HerdrError as e:
            panes, err = None, str(e)
        with self._lock:
            self._panes = (time.monotonic(), panes, err)
        return panes

    def herdr_error(self) -> str | None:
        return self._panes[2]

    def allowed(self, pane: str) -> dict:
        """The registry role of a pane the UI may read and type into; Refused (403) for any other pane."""
        if not PANE_RE.match(pane or ""):
            raise Refused(f"bad pane id {pane!r}")
        role = self.store.pane_roles().get(pane)
        if not role:
            raise Refused(f"pane {pane} is not a coordinator or worker in any project's registry", 403)
        return role

    # ---------------------------------------------------------------- reads
    def overview(self) -> dict:
        panes = self.panes()
        projects = []
        for name in self.store.project_names():
            rec = self.store.project(name)
            needs = self.store.needs(name, panes)
            projects.append(
                {
                    "name": name,
                    "description": rec.get("description") or "",
                    "writes": rec.get("writes") or [],
                    "needs": needs["count"],
                    "ready": needs["ready"],
                    "running": needs["running"],
                    "coordinator": self.coordinator_status(name, panes),
                    # the items behind the count, for the cross-project queue and inbox
                    "attention": {k: needs[k] for k in ("dialogs", "blocked", "failed", "todos")},
                }
            )
        return {"projects": projects, "herdr": {"ok": panes is not None, "error": self.herdr_error()}}

    def coordinator_status(self, name: str, panes: dict | None) -> str:
        """working | idle | blocked | done | not running | unknown (Herdr unreachable)."""
        pane = (self.store.registry(name).get("coordinator") or {}).get("pane_id")
        if panes is None:
            return "unknown"
        p = panes.get(pane) if pane else None
        if not p or not p.get("agent"):
            return "not running"
        return p.get("agent_status") or "unknown"

    def coordinator_info(self, name: str) -> dict:
        coord = self.store.registry(name).get("coordinator") or {}
        sid = coord.get("session_id")
        info = {"pane": coord.get("pane_id"), "session_id": sid, "model": None, "effort": None, "context_pct": None}
        path = find_transcript(self.cfg.claude_projects, sid)
        if path:
            with self._lock:
                reader = self._readers.get(name)
                if not reader or reader.path != path:
                    reader = self._readers[name] = TranscriptReader(path)
            reader.read_new()
            info.update(reader.info())
        return info

    def chat_older(self, name: str, session: str, before: int) -> dict:
        """An older page of the coordinator's chat, ending at byte `before` of its current transcript."""
        self.store.check_project(name)
        sid = (self.store.registry(name).get("coordinator") or {}).get("session_id")
        if not session or session != sid:
            raise Refused("the coordinator's session changed: reload the chat", 409)
        path = find_transcript(self.cfg.claude_projects, sid)
        if not path:
            raise Refused("no transcript for the coordinator's session", 404)
        items, start = read_before(path, before)
        return {"items": items, "start": start}

    def status_rows(self, name: str, max_age: float = 8.0) -> list[dict]:
        """`coord status --json --no-sync` for one project: its active tasks (read-only: --no-sync never writes)."""
        at, rows = self._status_cache.get(name, (0.0, []))
        if time.monotonic() - at < max_age:
            return rows
        r = self.coord(["status", "--json", "--no-sync"], name, read=True)
        try:
            rows = json.loads(r.stdout) if r.returncode == 0 else []
        except ValueError:
            rows = []
        self._status_cache[name] = (time.monotonic(), rows)
        return rows

    def workers(self, name: str, panes: dict | None, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        reg = self.store.registry(name)
        tasks = reg.get("tasks") or {}
        rows = {r.get("task"): r for r in self.status_rows(name)}  # active tasks, with verified model and context
        for tid, task in tasks.items():  # finished tasks stay on the board while their worker is open, or an hour
            worker = task.get("worker") or {}
            changed = ts_of(task.get("updated")) or 0
            if tid in rows or task.get("state") not in TERMINAL or not worker:
                continue
            if worker.get("status") == "closed" and now - changed > 3600:
                continue
            report = self.store.report(name, tid)
            rows[tid] = {
                "task": tid,
                "model": (task.get("model") or "-").removeprefix("claude-"),
                "effort": task.get("effort"),
                "ctx": None,
                "live": self.store.live(task, panes),
                "report": report.get("state"),
                "headline": report.get("headline"),
            }
        out = []
        for tid, row in rows.items():
            task = tasks.get(tid)
            if not task or task.get("state") == "planned":
                continue
            worker = task.get("worker") or {}
            launched = ts_of(worker.get("launched"))
            review = read_json(self.store.task_file(name, tid, "review_json"), None) or {}
            result = self.store.task_file(name, tid, "result")
            out.append(
                {
                    "task": tid,
                    "title": (task.get("title") or tid).splitlines()[0][:200],
                    "state": task.get("state"),
                    "live": row.get("live"),
                    "report": row.get("report"),
                    "model": row.get("model"),
                    "effort": row.get("effort"),
                    "ctx": row.get("ctx"),
                    "headline": None if row.get("headline") in (None, "-") else row.get("headline"),
                    "next": row.get("next"),
                    "pane": worker.get("pane_id") if worker.get("status") != "closed" else None,
                    "runtime_s": int(now - launched) if launched else None,
                    "review": review.get("verdict"),
                    "has_result": result.exists(),
                    "has_review": self.store.task_file(name, tid, "review").exists(),
                    "has_diff": bool(task.get("worktrees")),
                    "stream": task.get("stream"),
                }
            )
        order = {"blocked": 0, "failed": 1, "running": 2, "ready_for_review": 3, "validated": 4, "cancelled": 5}
        out.sort(key=lambda w: (order.get(w["state"], 9), w["task"]))
        return out

    def project_view(self, name: str) -> dict:
        self.store.check_project(name)
        rec = self.store.project(name)
        panes = self.panes()
        needs = self.store.needs(name, panes)
        coordinator = self.coordinator_info(name)
        coordinator["status"] = self.coordinator_status(name, panes)
        return {
            "name": name,
            "description": rec.get("description") or "",
            "writes": rec.get("writes") or [],
            "coordinator": coordinator,
            "needs": needs,
            "workers": self.workers(name, panes),
            "streams": self.store.streams(name),
            "events": self.store.events(name),
            "watcher": self.store.watcher_alive(name),
            "herdr": {"ok": panes is not None, "error": self.herdr_error()},
        }

    def dialog(self, pane: str) -> dict:
        role = self.allowed(pane)
        text = self.herdr.read(pane, "text").get("text", "")
        return {"pane": pane, "role": role, **parse_dialog(text)}

    def task_text(self, name: str, tid: str, which: str) -> str:
        self.store.check_project(name)
        if tid not in (self.store.registry(name).get("tasks") or {}):
            raise Refused(f"unknown task {tid!r}", 404)
        if which == "diff":
            return self.diff(name, tid)
        path = self.store.task_file(name, tid, which)
        if not path.exists():
            raise Refused(f"{path.name} does not exist yet", 404)
        return path.read_text(errors="replace")

    def diff(self, name: str, tid: str) -> str:
        task = self.store.registry(name)["tasks"][tid]
        parts = []
        for w in task.get("worktrees") or []:
            wt, base = w.get("worktree"), w.get("base_commit") or ""
            if not wt or not re.fullmatch(r"[0-9a-f]{7,64}", base) or not Path(wt).is_dir():
                parts.append(f"# {w.get('repo')}: worktree not available")
                continue
            argv = [self.cfg.git_bin, "-C", wt, "diff", base]
            self.audit.log_read(["git", "-C", wt, "diff", base], project=name)
            r = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            parts.append(f"# {w.get('repo')}: git -C {wt} diff {base[:12]}\n{r.stdout or r.stderr or '(no diff)'}")
        return "\n".join(parts) or "(no worktrees)"

    def stream_show(self, name: str, stream: str) -> str:
        self.store.check_project(name)
        if not NAME_RE.match(stream or ""):
            raise Refused(f"bad stream name {stream!r}")
        r = self.coord(["stream", "show", stream], name, read=True)
        if r.returncode:
            raise Refused(r.stderr.strip() or f"exit {r.returncode}", 502)
        return r.stdout

    def repos(self) -> dict:
        owners = self.store.owners()
        in_use = self.store.worktrees_in_use()
        rows = []
        for name, r in sorted(self.store.repos().items()):
            rows.append(
                {
                    "name": name,
                    "path": r.get("path"),
                    "kind": r.get("kind") or "repo",
                    "writer": owners.get(name),
                    "shared_paths": r.get("shared_paths") or [],
                    "in_use": in_use.get(name, []),
                }
            )
        return {"repos": rows, "projects": self.store.project_names()}

    # -------------------------------------------------------------- actions
    def send_chat(self, name: str, text: str) -> dict:
        """Type a message into the project's coordinator pane, then enter."""
        self.store.check_project(name)
        text = (text or "").strip()
        if not text:
            raise Refused("empty message")
        if len(text) > MSG_MAX:
            raise Refused(f"message is {len(text)} chars (max {MSG_MAX})")
        pane = (self.store.registry(name).get("coordinator") or {}).get("pane_id")
        if not pane:
            raise Refused(f"project {name} has no coordinator pane in its registry", 409)
        self.allowed(pane)
        p = (self.panes(max_age=0) or {}).get(pane)
        if not p or not p.get("agent"):
            raise Refused(f"the {name} coordinator is not running in pane {pane}", 409)
        if p.get("agent_status") == "blocked":
            raise Refused("the coordinator is at a dialog: answer it first (Needs you)", 409)
        self.herdr.send_text(pane, text)
        self.herdr.call("pane.send_input", {"pane_id": pane, "keys": ["enter"]})
        self.audit.log("input", pane=pane, project=name, role="coordinator", kind="chat", text=text)
        return {"ok": True, "pane": pane}

    def input(self, pane: str, data: str | None = None, keys: list | None = None) -> dict:
        """Terminal input (xterm onData) or named keys, to an allowlisted pane only."""
        role = self.allowed(pane)
        if keys is not None:
            if not isinstance(keys, list) or not keys or len(keys) > 20:
                raise Refused("keys must be a non-empty list")
            keys = [str(k) for k in keys]
            bad = [k for k in keys if k not in ALLOWED_KEYS]
            if bad:
                raise Refused(f"keys not allowed: {bad}")
            self.herdr.send_keys(pane, keys)
            self.audit.log("input", pane=pane, **role, kind="keys", keys=keys)
            return {"ok": True, "sent": [{"keys": keys}]}
        data = str(data or "")
        if not data or len(data) > MSG_MAX:
            raise Refused("input must be 1-8000 chars")
        parts = split_input(data)
        for part in parts:
            self.herdr.call("pane.send_input", {"pane_id": pane, **part})
        self.audit.log("input", pane=pane, **role, kind="terminal", data=data)
        return {"ok": True, "sent": parts}

    def answer(self, pane: str, option: int) -> dict:
        """Pick option n of the dialog on the pane's screen now: arrow keys from the selected option, then enter."""
        role = self.allowed(pane)
        d = parse_dialog(self.herdr.read(pane, "text").get("text", ""))
        try:
            keys = keys_for_option(d, int(option))
        except ValueError as e:
            raise Refused(str(e), 409) from e
        self.herdr.send_keys(pane, keys)
        label = next(o["label"] for o in d["options"] if o["n"] == int(option))
        self.audit.log("input", pane=pane, **role, kind="dialog", option=int(option), label=label, keys=keys)
        return {"ok": True, "keys": keys, "label": label}

    def todo_done(self, name: str, n: int) -> dict:
        self.store.check_project(name)
        if not isinstance(n, int) or n < 1:
            raise Refused("todo number must be a positive integer")
        return self._result(self.coord(["todo", "done", str(n)], name))

    def default_project(self, project: str | None) -> str | None:
        """The project a command runs as: the one given if it exists, else the first project (None without any).

        `coord repo add` without a project writes the legacy root registry instead of the shared repo index."""
        names = self.store.project_names()
        if project and project in names:
            return project
        return names[0] if names else None

    def repo_register(self, project: str | None, name: str, path: str, kind: str, shared: list) -> dict:
        project = self.default_project(project)
        if not ID_RE.match(name or ""):
            raise Refused("repo name: [a-z0-9][a-z0-9-], max 48 chars")
        if kind not in ("repo", "monorepo"):
            raise Refused("kind must be repo or monorepo")
        p = Path(os.path.expanduser(path or ""))
        if not p.is_absolute() or not p.is_dir():
            raise Refused(f"{path!r} is not an existing absolute folder")
        args = ["repo", "add", name, str(p), "--kind", kind]
        for s in shared or []:
            s = str(s).strip()
            if s:
                if s.startswith("-") or len(s) > 300:
                    raise Refused(f"bad shared path {s!r}")
                args += ["--shared", s]
        return self._result(self.coord(args, project))

    def ask(self, project: str, writer: str, text: str) -> dict:
        self.store.check_project(project)
        self.store.check_project(writer)
        if project == writer:
            raise Refused("this project writes that repo; no request is needed")
        text = (text or "").strip()
        if not text or len(text) > 4000:
            raise Refused("the request must be 1-4000 chars")
        return self._result(self.coord(["ask", writer, text], project))

    def start_coordinator(self, name: str) -> dict:
        """`coord-coordinator --project <name> [--resume <session>]`: creates or focuses its Herdr workspace."""
        self.store.check_project(name)
        sid = (self.store.registry(name).get("coordinator") or {}).get("session_id")
        if self.coordinator_status(name, self.panes(max_age=0)) not in ("not running",):
            raise Refused(f"the {name} coordinator is running (or Herdr is unreachable)", 409)
        args = ["--project", name] + (["--resume", sid] if sid and re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid) else [])
        return self._start(name, args)

    def _start(self, name: str, args: list[str]) -> dict:
        self._refuse_own_workspace(name)
        env = self.coord_env(None)  # same root as every coord call (matters with --root); no project, role or task
        r = self.run([self.cfg.coordinator_bin, *args], ["coord-coordinator", *args], env=env, timeout=60)
        return self._result(r)

    def _refuse_own_workspace(self, name: str) -> None:
        """coord-coordinator starts Claude in the calling pane when that pane is already in the project's
        workspace (`coord project open` prints `here`). From this server that would run Claude headless here."""
        mine = os.environ.get("HERDR_WORKSPACE_ID")
        if not mine:
            return
        try:
            for w in self.herdr.workspaces():
                wid = w.get("workspace_id") or w.get("id")
                label = w.get("label") or w.get("custom_name") or w.get("name")
                if wid == mine and label == name:
                    raise Refused(f"this server runs in project {name}'s Herdr workspace; start it from there", 409)
        except HerdrError as e:
            raise Refused(f"Herdr unreachable: {e}", 502) from e

    @staticmethod
    def _result(r: subprocess.CompletedProcess) -> dict:
        out = (r.stdout + r.stderr).strip()
        if r.returncode:
            raise Refused(out.removeprefix("coord: ") or f"exit {r.returncode}", 400)
        return {"ok": True, "out": out}

    # --------------------------------------------------------- new project
    def plan_project(self, body: dict) -> dict:
        """Validate the wizard's fields and list the exact commands it would run (nothing runs here)."""
        errors: list[str] = []
        checks: list[dict] = []
        mode = body.get("mode") if body.get("mode") in ("new", "existing") else "new"
        name = str(body.get("name") or "").strip()
        frm = self.default_project(body.get("from") or None)  # repo add needs a project to write the shared index
        if not NAME_RE.match(name):
            errors.append("Name: [a-z][a-z0-9-], max 32 chars")
        elif name in self.store.project_names():
            errors.append(f"Project {name} already exists")
        raw = str(body.get("path") or "").strip()
        path = Path(os.path.expanduser(raw)) if raw else None
        if not path or not path.is_absolute():
            errors.append("Folder: give an absolute path (~ is fine)")
        repo = str(body.get("repo") or "").strip() or (name if NAME_RE.match(name) else "")
        registered = None
        if path and path.is_absolute():
            if mode == "new":
                if path.exists() and (not path.is_dir() or any(path.iterdir())):
                    errors.append(f"{path} exists and is not empty: choose 'Use a folder I have'")
            else:
                top = self._git_top(path)
                if not top:
                    errors.append(f"{path} is not inside a git repo")
                else:
                    path = top
            for rname, r in self.store.repos().items():
                if r.get("path") == str(path):
                    registered = rname
            if registered:
                repo = registered
                checks.append({"ok": True, "text": f"Already registered as repo {registered}."})
        if not ID_RE.match(repo or ""):
            errors.append("Repo name: [a-z0-9][a-z0-9-], max 48 chars")
        elif not registered:
            other = self.store.repos().get(repo)
            if other:
                errors.append(f"Repo name {repo} is registered for {other.get('path')}")
        writer = self.store.owners().get(repo)
        if writer:
            errors.append(f"Repo {repo} is written by project {writer}; ask {writer} or pick another repo")
        elif repo and not errors:
            checks.append({"ok": True, "text": "Free: no project writes this repo yet."})
        desc = " ".join(str(body.get("description") or "").split())
        if len(desc) > 200:
            errors.append("Description: max 200 chars")
        facts = {}
        for key in FACT_LINES:
            v = " ".join(str(body.get(key) or "").split())
            if len(v) > FACT_MAX:
                errors.append(f"{key}: max {FACT_MAX} chars")
            facts[key] = v
        steps = []
        if mode == "new" and path:
            steps.append({"kind": "git", "argv": ["git", "init", "-b", "main", str(path)]})
        if not registered and path:
            steps.append({"kind": "coord", "argv": ["coord", "repo", "add", repo, str(path)], "project": frm})
        add = ["coord", "project", "add", name, "--write", repo] + (["--description", desc] if desc else [])
        steps.append({"kind": "coord", "argv": add, "project": frm})
        start_dir = Path(os.environ.get("COORD_PROJECTS_DIR", "~/coord")).expanduser() / name
        if any(facts.values()):
            steps.append({"kind": "facts", "argv": [], "text": f"write the Project facts into {start_dir}/CLAUDE.md"})
        if body.get("start"):
            steps.append({"kind": "start", "argv": ["coord-coordinator", "--project", name]})
        for s in steps:
            s["display"] = s.get("text") or display(s["argv"], s.get("project"))
        return {
            "ok": not errors,
            "errors": errors,
            "checks": checks,
            "steps": steps,
            "name": name,
            "repo": repo,
            "path": str(path) if path else None,
            "facts": facts,
            "start_dir": str(start_dir),
        }

    def _git_top(self, path: Path) -> Path | None:
        if not path.is_dir():
            return None
        r = subprocess.run(
            [self.cfg.git_bin, "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
        )
        return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None

    def create_project(self, body: dict) -> dict:
        """Run the plan step by step; stop at the first failure. Returns each step with its output."""
        plan = self.plan_project(body)
        if not plan["ok"]:
            raise Refused("; ".join(plan["errors"]))
        done = []
        for step in plan["steps"]:
            try:
                out = self._run_step(step, plan)
            except Refused as e:
                done.append({**step, "ok": False, "out": str(e)})
                return {"ok": False, "steps": done, "project": plan["name"]}
            done.append({**step, "ok": True, "out": out})
        return {"ok": True, "steps": done, "project": plan["name"]}

    def _run_step(self, step: dict, plan: dict) -> str:
        argv = step["argv"]
        if step["kind"] == "git":
            r = self.run([self.cfg.git_bin, *argv[1:]], argv)
            return self._result(r)["out"]
        if step["kind"] == "coord":
            return self._result(self.coord(argv[1:], step.get("project")))["out"]
        if step["kind"] == "facts":
            return self.write_facts(plan["name"], plan["facts"])
        if step["kind"] == "start":
            return self._start(plan["name"], argv[1:])["out"]
        raise Refused(f"unknown step {step['kind']}")

    def write_facts(self, name: str, facts: dict) -> str:
        """Fill the empty Project facts lines of the new project's start-folder CLAUDE.md (never other lines)."""
        rec = self.store.project(name)
        start = Path(rec.get("start_dir") or Path("~/coord").expanduser() / name).expanduser()
        path = start / "CLAUDE.md"
        try:
            text = path.read_text()
        except OSError as e:
            raise Refused(f"cannot read {path}: {e}") from e
        lines = text.splitlines(keepends=True)
        filled = []
        for key, prefix in FACT_LINES.items():
            value = facts.get(key)
            if not value:
                continue
            for i, ln in enumerate(lines):
                if ln.rstrip("\n").rstrip() == prefix:
                    lines[i] = f"{prefix} {value}\n"
                    filled.append(key)
                    break
        if filled:
            tmp = path.with_suffix(".md.web-tmp")
            tmp.write_text("".join(lines))
            os.replace(tmp, path)
        self.audit.log("write", path=str(path), project=name, facts=clip({k: facts[k] for k in filled}))
        return f"filled {', '.join(filled) or 'nothing'} in {path}"
