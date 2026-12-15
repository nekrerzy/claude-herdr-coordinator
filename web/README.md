# web/ — coord web UI

One browser page over coord: the project list with what needs you, a chat with each project's coordinator, dialog
answers and todos, workers, ledgers, full terminals, a new-project wizard and the repo registry. Claude Code keeps
running in Herdr exactly as before; this is a front end over it. Python stdlib only; no build step.

## Run it

In any Herdr pane (not a coord worker: workers are denied Herdr and coordinator commands):

```
coord-web                  # linked by scripts/install.sh; same as web/run.sh or python3 web/coord_web/server.py
```

It prints a login URL with a one-time token. Open it in a browser on the same machine. Press Enter in the server's
terminal for a new one-time login URL (another browser, or after a cookie loss). Ctrl-C stops it.

Options: `--port N` (or `COORD_WEB_PORT`), `--socket PATH` (default `HERDR_SOCKET_PATH` or
`~/.config/herdr/herdr.sock`), `--root DIR` (coord root; default `COORD_ROOT` or `~/.local/share/coord`).
Herdr sets `HERDR_SOCKET_PATH` in its panes, so the socket default is right on Linux and macOS alike; outside a
pane, or if Herdr puts its socket elsewhere, pass `--socket`. `coord doctor` checks the socket and the port.
The UI prints the login link and never opens a browser itself. It reads the same paths on Linux and macOS:
`~/.claude/projects` (Claude Code transcripts) and `~/.local/share/coord` (or `COORD_ROOT` / `COORD_HOME`).

## Screens

One grid for every screen: a top bar (watcher and Herdr health, light/dark switch), a left rail and the content
column; from 1440 px a right column. Below 1150 px the rail moves into a menu, below 940 px panels stack.

- **Rail**: Needs you (all projects; opens the grouped inbox), Overview / Coordinator / Ledger of the project in
  view, every project under `<root>/projects/` with Need / Run / Ready counts ("Idle" when its coordinator is not
  running and nothing is open), New project, Repos, Terminals, and the coordinator's state, model and context.
- **Project**: three views with one job each. From 1440 px a right column shows this project's Needs you (dialogs,
  blocked, failed, todos; "All projects" opens the inbox of every project) and, under it, the view's companion panel.
  - *Overview* (`#/p/<name>`): five tiles that filter the worker list (All, Needs you, Running, Ready for review,
    Validated); the list with the selected worker's detail (a pending approval with its screen and option buttons,
    the review verdict, the latest report, todos with Copy command and Mark done; Review / Result / Diff open a
    drawer). Right column: Recent events (from the project's `events.jsonl`).
  - *Coordinator* (`#/p/<name>/chat`): the coordinator's chat, full height, drawn live from its Claude Code
    transcript. Each turn has a header (You, Coordinator, or You ran for a `!` command, and the time); consecutive
    messages of one speaker share it; tool calls stay collapsed in the coordinator's turn; a `!` command shows its
    output collapsed (first 40 lines, then Show all), and Claude Code's caveat text is never shown. Right column:
    the project's Workers (task, state, model, context); one opens its detail in a drawer.
  - *Ledger* (`#/p/<name>/ledger[/<stream>]`): a stream picker, then the stream's Next, State, Decisions, Facts
    (with their sources) and Log (newest first, collapsible) as panels.
- **Terminals** (`#/terminals`, `#/term/<pane>`): any coordinator or active worker pane in xterm.js, with input.
  Streams `herdr terminal session observe` (unwrapped from its JSON/base64 lines) and falls back to polling
  `pane.read`.
- **New project** (`#/new`): create a folder with `git init -b main` or use an existing repo; `coord repo add`,
  `coord project add --write`, the Project facts into the new start folder's `CLAUDE.md`, then
  `coord-coordinator --project <name>`. "What will run" shows the exact commands, and a confirmation lists them again
  before anything runs.
- **Repos** (`#/repos[/<repo>]`): every registered repo with its writer project and shared paths; Register repo
  (`coord repo add`); for a repo another project writes, "Ask <writer> for a change" (`coord ask <writer> "..."` from
  the project you were viewing).

Overlays are native `<dialog>` elements: the page behind is inert, Tab stays inside, Esc closes the top one and focus
returns to the control that opened it.

**Theme**: light or dark from the bar's switch, kept per browser (`localStorage` `coord.theme`); without a choice it
follows the system (`prefers-color-scheme`). **Fonts**: Atkinson Hyperlegible Next (400/500/600/700) and JetBrains
Mono (400/500/700), Latin subsets, vendored in `coord_web/static/fonts/` under the SIL Open Font License 1.1 (each
folder has its `LICENSE`), loaded with `font-display: swap` and system fallbacks.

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
python3 web/tests/demo.py      # the UI on the design's sample data (payments-api), safe to click everything
                               # (--markdown adds a message using every Markdown element)
```
