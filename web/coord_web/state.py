"""Read-only views of coord's state files under the coord root. Nothing here writes: the coord CLI owns every file.

Layout (coord's projects mode): <root>/projects/<name>/{project.json, registry.json, todo.jsonl, streams/,
tasks/<id>/{status.json, result.md, review.json, review.md}} and the shared <root>/projects/repos.json.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")  # coord's project / stream names
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")  # coord's task / repo ids
TERMINAL = ("validated", "cancelled")
GONE = ("exited", "gone", "replaced")
DONE_WINDOW = 3600
STREAM_SECTIONS = ("next", "state", "decisions", "facts", "log")
# events.jsonl kinds shown as a project's recent events (worker reports, state changes, review verdicts, requests);
# watcher observations, pane bookkeeping and coordinator prompts to workers are left out
EVENT_KINDS = frozenset(
    {"task_added", "state", "review", "cancelled", "answer", "request"}
    | {"running", "ready_for_review", "blocked", "blocked_dialog", "failed", "exited", "idle_no_report"}
)
EVENTS_TAIL = 128 * 1024


def coord_root() -> Path:
    """COORD_ROOT, else the root above a project COORD_HOME, else COORD_HOME, else ~/.local/share/coord."""
    if os.environ.get("COORD_ROOT"):
        return Path(os.environ["COORD_ROOT"]).expanduser()
    home = os.environ.get("COORD_HOME")
    if home:
        h = Path(home).expanduser()
        return h.parent.parent if (h / "project.json").exists() else h
    return Path("~/.local/share/coord").expanduser()


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path) as fh:
            for line in fh:
                try:
                    v = json.loads(line)
                except ValueError:
                    continue
                if isinstance(v, dict):
                    out.append(v)
    except OSError:
        pass
    return out


def ts_of(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except (TypeError, ValueError):
        return None


class Store:
    """Reads one coord root. `panes` (pane_id -> Herdr pane record) supplies live agent status when known."""

    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def projects_dir(self) -> Path:
        return self.root / "projects"

    def check_project(self, name: str) -> str:
        if not NAME_RE.match(name or "") or not (self.projects_dir / name / "project.json").is_file():
            raise KeyError(f"unknown project {name!r}")
        return name

    def project_names(self) -> list[str]:
        return sorted(p.parent.name for p in self.projects_dir.glob("*/project.json") if NAME_RE.match(p.parent.name))

    def project(self, name: str) -> dict:
        return read_json(self.projects_dir / self.check_project(name) / "project.json", {}) or {}

    def home(self, name: str) -> Path:
        return self.projects_dir / self.check_project(name)

    def registry(self, name: str) -> dict:
        return read_json(self.home(name) / "registry.json", {}) or {}

    def repos(self) -> dict:
        return (read_json(self.projects_dir / "repos.json", {}) or {}).get("repos", {}) or {}

    def owners(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for name in self.project_names():
            for repo in (read_json(self.projects_dir / name / "project.json", {}) or {}).get("writes", []):
                out.setdefault(repo, name)
        return out

    def todos(self, name: str, include_done: bool = False) -> list[dict]:
        """Fold todo.jsonl (append-only add/done events) the way coord's load_todos does."""
        items: dict[int, dict] = {}
        for ev in read_jsonl(self.home(name) / "todo.jsonl"):
            if ev.get("op") == "add" and isinstance(ev.get("id"), int):
                items[ev["id"]] = {k: ev.get(k) for k in ("id", "ts", "task", "stream", "text", "cmd", "where")}
                items[ev["id"]]["done"] = None
            elif ev.get("op") == "done" and ev.get("id") in items:
                items[ev["id"]]["done"] = ev.get("ts")
        out = [items[i] for i in sorted(items)]
        return out if include_done else [t for t in out if not t["done"]]

    def report(self, name: str, task_id: str) -> dict:
        return read_json(self.home(name) / "tasks" / task_id / "status.json", {}) or {}

    def task_file(self, name: str, task_id: str, which: str) -> Path:
        if not ID_RE.match(task_id or ""):
            raise KeyError(f"bad task id {task_id!r}")
        files = {"result": "result.md", "review": "review.md", "review_json": "review.json"}
        return self.home(name) / "tasks" / task_id / files[which]

    def streams(self, name: str) -> list[dict]:
        out = []
        for ledger in sorted((self.home(name) / "streams").glob("*/ledger.md")):
            sections = parse_ledger(ledger.read_text(errors="replace"))
            decisions = [ln.strip().lstrip("-*").strip() for ln in sections.get("decisions", "").splitlines()]
            decisions = [d for d in decisions if d]
            out.append(
                {
                    "name": ledger.parent.name,
                    "next": sections.get("next", ""),
                    "state": sections.get("state", ""),
                    "decision": decisions[-1][:300] if decisions else "",  # the latest decision, if any
                    "updated": ledger.stat().st_mtime,
                }
            )
        out.sort(key=lambda s: -s["updated"])
        return out

    def events(self, name: str, limit: int = 20) -> list[dict]:
        """The project's latest meaningful events from coord's events.jsonl, newest first (reads only its tail)."""
        path = self.home(name) / "events.jsonl"
        try:
            with open(path, "rb") as fh:
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(0, size - EVENTS_TAIL))
                data = fh.read()
        except OSError:
            return []
        lines = data.split(b"\n")
        if size > EVENTS_TAIL:
            lines = lines[1:]  # a partial first line
        out = []
        for raw in reversed(lines):
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("kind") not in EVENT_KINDS:
                continue
            out.append(
                {
                    "ts": ev.get("ts"),
                    "task": ev.get("task"),
                    "kind": ev.get("kind"),
                    "text": str(ev.get("text") or "")[:300],
                }
            )
            if len(out) >= limit:
                break
        return out

    def watcher_alive(self, name: str) -> bool:
        """Whether the project's watcher process (watcher.pid) is alive."""
        try:
            pid = int((self.home(name) / "watcher.pid").read_text().strip())
            os.kill(pid, 0)
        except (OSError, ValueError):
            return False
        return True

    # ------------------------------------------------------------------ live
    def live(self, task: dict, panes: dict[str, dict] | None) -> str:
        """A task worker's live state from Herdr's pane list: its agent status, or exited/gone; unknown offline."""
        pane = (task.get("worker") or {}).get("pane_id")
        if not pane:
            return "none"
        if panes is None:
            return "unknown"
        p = panes.get(pane)
        if not p:
            return "gone"
        return p.get("agent_status") or ("exited" if not p.get("agent") else "unknown")

    def needs(self, name: str, panes: dict[str, dict] | None, now: float | None = None) -> dict:
        """What needs the user in one project, by the coord-board rules (herdr/coord-board snapshot.py `place`).

        Returns dialogs (a coordinator or worker pane at a dialog), blocked and failed tasks, open todos, the count
        for the sidebar badge, and the numbers of tasks ready for review and of workers running.
        """
        now = time.time() if now is None else now
        reg = self.registry(name)
        tasks = reg.get("tasks", {}) or {}
        dialogs, blocked, failed = [], [], []
        ready = running = 0
        coord = reg.get("coordinator") or {}
        cpane = coord.get("pane_id")
        if panes is not None and cpane and (panes.get(cpane) or {}).get("agent_status") == "blocked":
            dialogs.append({"pane": cpane, "role": "coordinator", "task": None, "title": "coordinator"})
        for tid, task in tasks.items():
            state = task.get("state")
            report = self.report(name, tid)
            if (
                state not in TERMINAL
                and report.get("state")
                and report.get("seq", 0) > task.get("synced_report_seq", 0)
            ):
                state = report["state"]  # an unsynced worker report wins, as coord's board shows it
            live = self.live(task, panes)
            worker = task.get("worker") or {}
            entry = {
                "task": tid,
                "title": (task.get("title") or tid).splitlines()[0][:200],
                "headline": report.get("headline"),
                "pane": worker.get("pane_id"),
                "role": "worker",
            }
            if live == "blocked" and state in ("running", "blocked", "ready_for_review"):
                dialogs.append(entry)
            elif state == "running" and live not in ("idle", "done", *GONE):
                running += 1  # working, as the page labels it (not stopped, exited or at a dialog)
            elif state == "blocked":
                blocked.append(entry)
            elif state == "failed":
                failed.append(entry)
            elif state == "ready_for_review":
                ready += 1
        todos = self.todos(name)
        count = len(dialogs) + len(blocked) + len(failed) + len(todos)
        return {
            "dialogs": dialogs,
            "blocked": blocked,
            "failed": failed,
            "todos": todos,
            "count": count,
            "ready": ready,
            "running": running,
        }

    def pane_roles(self) -> dict[str, dict]:
        """pane_id -> {project, role, task} for every pane the UI may type into: each project's coordinator and the
        workers of tasks that are not finished (a validated task's worker only until coord closes it)."""
        out: dict[str, dict] = {}
        for name in self.project_names():
            reg = self.registry(name)
            coord = reg.get("coordinator") or {}
            if coord.get("pane_id"):
                out[coord["pane_id"]] = {"project": name, "role": "coordinator", "task": None}
            for tid, task in (reg.get("tasks") or {}).items():
                w = task.get("worker") or {}
                if not w.get("pane_id") or w.get("status") == "closed":
                    continue
                if task.get("state") in ("planned", "cancelled"):
                    continue
                out.setdefault(w["pane_id"], {"project": name, "role": "worker", "task": tid})
        return out

    def worktrees_in_use(self) -> dict[str, list[dict]]:
        """repo -> the worktrees of unfinished tasks, across projects."""
        out: dict[str, list[dict]] = {}
        for name in self.project_names():
            for tid, task in (self.registry(name).get("tasks") or {}).items():
                if task.get("state") in TERMINAL:
                    continue
                for w in task.get("worktrees") or []:
                    out.setdefault(w.get("repo"), []).append(
                        {"project": name, "task": tid, "branch": w.get("branch"), "mode": w.get("mode")}
                    )
        return out


def parse_ledger(text: str) -> dict[str, str]:
    """`## Next` / `## State` … sections of a stream ledger, keyed by lower-case name."""
    out: dict[str, str] = {}
    cur = None
    buf: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1).strip().lower(), []
        elif cur:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out
