# web/ — coord web UI

One browser page over coord: the project list with what needs you, a chat with each project's coordinator, dialog
answers and todos, workers, ledgers, full terminals, a new-project wizard and the repo registry. Claude Code keeps
running in Herdr exactly as before; this is a front end over it. Python stdlib only; no build step.

## Run it

In any Herdr pane (not a coord worker: workers are denied Herdr and coordinator commands):

```
web/run.sh                 # same as: python3 web/coord_web/server.py --port 24290
```

It prints a login URL with a one-time token. Open it in a browser on the same machine. Press Enter in the server's
terminal for a new one-time login URL (another browser, or after a cookie loss). Ctrl-C stops it.

Options: `--port N` (or `COORD_WEB_PORT`), `--socket PATH` (default `HERDR_SOCKET_PATH` or
`~/.config/herdr/herdr.sock`), `--root DIR` (coord root; default `COORD_ROOT` or `~/.local/share/coord`).

## Screens

- **Sidebar**: every project under `<root>/projects/`, with an amber badge for what needs you (dialogs, blocked and
  failed tasks, open todos) or "N ready" for tasks ready for review; "· idle" when its coordinator is not running.
- **Project**: the coordinator's chat, drawn live from its Claude Code transcript (session id from the project's
  `registry.json`). Send types into the coordinator's Herdr pane, then Enter. The status line says when it is working,
  at a dialog (sending is off until you answer it) or not running (with a Start button:
  `coord-coordinator --project <name> --resume <session>`). On the right: **Needs you** (dialogs with the screen's
  options as buttons plus ↑ ↓ Enter Esc; blocked/failed tasks; todos with Copy command and Mark done), **Workers**
  (state, verified model/effort, context, run time, review verdict, result/review/diff, terminal) and **Ledger**.
- **Terminals** / **Terminal**: any coordinator or active worker pane in xterm.js, with input. Streams
  `herdr terminal session observe` (unwrapped from its JSON/base64 lines) and falls back to polling `pane.read`.
- **New project**: create a folder with `git init -b main` or use an existing repo; `coord repo add`,
  `coord project add --write`, the Project facts into the new start folder's `CLAUDE.md`, then
  `coord-coordinator --project <name>`. "What will run" shows the exact commands before anything runs.
- **Repos**: every registered repo with its writer project and shared paths; `+ Register repo` (`coord repo add`);
  for a repo another project writes, "Ask <writer> for a change" (`coord ask <writer> "..."` from the project you
  were viewing).

## Security (deliberate auth decision)

- Binds 127.0.0.1 only. The Host header must be `127.0.0.1:<port>` or `localhost:<port>`.
- The startup token works once at `/login`; it is exchanged for a separate random session secret in an
  `HttpOnly; SameSite=Strict` cookie. Every other path, the page and its files included, checks that cookie.
- POSTs need `Content-Type: application/json`, `X-Coord-Web: 1` and a same-origin `Origin`.
- CSP: scripts only from this server, no inline script, no framing. xterm.js 6.0.0 and addon-fit 0.11.0,
  marked 18.4.1, DOMPurify 3.5.1 and highlight.js 11.12.0 (core plus a few languages) are vendored in
  `coord_web/static/vendor/` with their licenses; nothing loads from a CDN.
- Chat Markdown (`static/render.js`): every render goes through DOMPurify with a tag/attribute allowlist. Raw
  HTML in transcript text is shown as text, links keep only http(s)/mailto targets and open in a new tab with
  `rel="noopener noreferrer"`, and images become links.
- Input (chat, terminal, dialog keys) goes only to panes that are a coordinator or an unfinished task's worker in
  some project's `registry.json`. Named keys are limited to ↑ ↓ ← → Enter Esc Tab Shift-Tab Backspace Ctrl-C.
- Every input and every command the UI runs is appended to `<root>/web-audit.jsonl` (mode 0600). Text longer than
  200 chars is cut. Read-only commands (`coord status --json --no-sync`, `coord stream show`, `git diff`) are
  logged once per 10 minutes per command line.
- Every change goes through the coord CLI with `COORD_PROJECT` set to the project in view and
  `COORD_ROLE`/`COORD_TASK`/`COORD_HOME` removed. The UI never writes coord's JSON files. It writes two files of
  its own: the audit log and, in the wizard, the empty Project facts lines of the new project's `CLAUDE.md`.

## Develop

```
uv run pytest -q web/tests     # fake Herdr socket, fake coord, fixture transcripts; nothing real is touched
                               # (Markdown sanitising runs in headless Chromium, the chat list logic in Node;
                               #  both skip when the binary is missing)
ruff check web/                # web/ruff.toml (the repo's root config only lints bin/coord and tests/)
python3 web/tests/demo.py      # the UI on fake data, safe to click everything
```
