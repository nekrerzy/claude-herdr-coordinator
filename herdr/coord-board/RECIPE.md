# Coord Board

coord's workers as a board in the Herdr app. A pinned **Board** tab, with a yellow badge counting what needs you, opens one screen that shows:
- what needs you (a blocked worker, a worker at an approval dialog, a failed task, an open hand-off), with what it asks,
- what's working,
- what's ready to land (waiting for the coordinator's review),
- what finished in the last 24 hours,
- today's numbers.

The board only shows. It never merges, pushes, closes or sets anything: the coordinator session approves and lands work. Its buttons show a worker's screen, copy a hand-off's command (never run it), and open a task's `result.md` or links.

![Coord Board](preview.png)

It reads [coord](../../README.md) through its CLI and its home folder (`~/.local/share/coord`, or `$COORD_HOME`).

## What you see

Slate's palette: near-black `#121214`, JetBrains Mono for everything (Geist isn't installed here).

1. **Top bar, 38px.**
   - `C O O R D` in lilac `#b4a0db`.
   - **▦ Board** with a yellow `#ffb406` count badge when something needs you. It is the pinned first tab.
   - A divider, then the shown space's tabs (Herdr app spaces). Blocked tabs get a yellow dot, working ones a spinner.
   - The active one (Board or a tab) is underlined in lilac.
   - In Focus, tabs that don't need you fade.
   Under it, on the left, the **spaces sidebar** (220px): the shipped `spaces` mod. `ctrl-shift-b` hides and shows it.
2. **Today strip.** Five equal boxes:
   - `VALIDATED TODAY`: tasks the coordinator validated today, in green on a green tint, with 7 bars for the last 7 days (today solid, the rest at 30%). Counted from each task's state history in `registry.json`.
   - `NEEDS YOU` (yellow), `WORKING` (purple `#8f7fd1`), `READY TO LAND` (green `#53cf91`).
   - `OPEN TODOS`: every open hand-off (`coord todo list`), with the number of live workers under it.
3. **NEXT MOVE.** A yellow-bordered banner, shown while anything needs you: the most urgent card (a dialog, then blocked, then failed, then hand-offs; oldest first), with `<task> asks: “<question>”` or `<task>: #<n> <hand-off>`, its stream, how long it has waited, and **Copy** (the first hand-off), **Focus ⏎** and **Go to agent** when the worker's pane is still there.
4. **Stream chips.** `all n`, then one chip per coord stream (`-` for tasks without one) with its colour dot and count, plus a yellow dot when a card there needs you. A click filters, a second click clears. The key hint and **◎ Focus F** sit on the right.
5. **Four columns**, each scrolling on its own: NEEDS YOU (pulsing yellow dot), WORKING (spinner), READY TO LAND (green dot), DONE (blue `#6fb3f2` dot, `last 24h`). A card has a 3px left bar in its column's colour; the selected card gets a `#625187` border. Each card shows:
   - the Claude icon (Herdr's program icon), the stream chip, the task id and a timer: `waiting 16d` (yellow), `4m` (working), `ready 7h 04m` (green) or `validated 3h ago`. The timer runs from the task's last change: its registry `updated`, its last report or its newest hand-off.
   - the task's title, then the worker's last headline (muted).
   - NEEDS YOU: a box with what is asked: `ASKS YOU · at a dialog` and the question read off the worker's screen; `ASKS YOU · blocked` and the worker's headline; `ASKS YOU · ✗ failed`; or `NEEDS YOU` and the open hand-offs.
   - hand-offs: `#517 Verify on sandbox-private…  [Copy]`, up to 3 (2 outside NEEDS YOU, under `AFTER REVIEW`), then `+N more`. Copy puts the hand-off's command on the clipboard, or its text when it has no command, and turns into `Copied`.
   - a mark when something is off: `→ ✗ worker gone, no final report` (red), `→ ? stopped without a final report` (yellow), `↑ escalated to <task> (<state>)`, `↑ escalation of <task>`.
   - facts in mono: repos (`(ro)` for read-only), `model · effort` (with coord's `✓`, red when it shows `≠`), `ctx 221k/1M 22%`, `live working|idle|exited|gone`.
   - buttons: **Go to agent** (yellow in NEEDS YOU) when the worker's pane may still be there, **result.md** when the task has one, and up to 3 of the report's links (**Open link** for a URL, the file name for a path).
6. **Peek, 620px, beside the board** (hidden until used). A header with the stream chip, the task id, **Screen**, **result.md** (or the opened file's name) and **×**; a note line; then either the worker's screen (`coord peek <task> --lines 80`, read again every 3s while shown, mono 11px) or the file (Markdown rendered, scrolling; other files as plain lines). The note says the worker runs in the Herdr TUI and gives its pane, so the person answers it there or through the coordinator.
7. **Status bar, 24px.** Task count, working / need you / ready / done counts, open todos, any coord error in red, `coord read HH:MM · poll` (or `· watch`), and the clock.

## How it behaves

- **Reads** (`snapshot.py`, one run): `coord status --json --no-sync` (live worker state, verified model/effort, context use), `coord todo list --json` (open hand-offs), `registry.json` (every task, its worker, history and `updated`) and each task's `tasks/<id>/status.json` (the worker's last report: state, headline, `needs_user`, links). Nothing is written; `--no-sync` keeps coord status from folding reports into the registry. It reads again:
  - when coord writes `registry.json`, `todo.jsonl`, `inbox.jsonl` or `events.jsonl` (coord's watcher appends to `events.jsonl` when a worker's live status changes). It first tries `watchFolder` on the coord home; that home holds every task's temp folder (hundreds of thousands of directories), far over the 4096 limit, so the watch is rejected and the board checks those four files' mtime and size every 2s instead (`stat`), as `coord board` does. The status bar says `poll` or `watch`.
  - every 15s anyway, and on `r`.
- **Columns** (coord's task states are `planned running blocked ready_for_review validated failed cancelled`; a worker's live state is an agent status `working idle done blocked unknown`, or `none exited gone replaced`). An unsynced worker report (its `seq` above the task's `synced_report_seq`) counts as the state, as in `coord board`.

  | Column | Tasks | Mark |
  |---|---|---|
  | NEEDS YOU | state `blocked` | `dialog` if live `blocked`, else `blocked` |
  | NEEDS YOU | live `blocked` while `running` or `ready_for_review` (an approval or trust dialog) | `dialog` |
  | NEEDS YOU | state `failed` | `failed` |
  | NEEDS YOU | open hand-offs on a task that is `running`, `validated` or `cancelled` (push commands and decisions waiting) | `todo` |
  | NEEDS YOU | open hand-offs with no task: one card per stream | `todo` |
  | WORKING | `running` | none if live `working`; `stopped` if `idle`/`done`; `gone` if `exited`/`gone`/`replaced`; `unknown` otherwise |
  | READY TO LAND | `ready_for_review` (its hand-offs show under `AFTER REVIEW`: they are post-review steps) | none |
  | READY TO LAND | `validated` whose worker coord hasn't closed | `validated` |
  | DONE | `validated` (worker closed) or `cancelled`, changed in the last 24h | `validated` / `cancelled` |

  `planned` tasks without hand-offs aren't shown. An escalation (`coord escalate`) is its own task in its own column; the parent shows `↑ escalated to <child> (<state>)`.
- **Questions:** every 5s it runs `coord peek <task> --lines 40` on each task at a dialog and takes the lowest line that ends in a question, the same rule as Slate. A blocked report's question is its headline.
- **Go to agent:** coord's workers run in the Herdr TUI (`herdr`, panes like `wP:p2C`), not in herdr-core: `hc ls` lists none of them, so the app can't `agent.focus` them or show them in the `focus-term` block. Go to agent shows the peek block with `coord peek <task>` instead (read-only). It's offered only while the worker's pane may still be there (worker not closed by coord, live state not `gone`/`replaced`).
- **Focus:** opens the peek on the picked NEEDS YOU task's screen; every other column, the strip and the chips fade to 18%. Picking another NEEDS YOU card switches the screen. Esc or F leaves.
- **result.md / links:** the peek shows the task's `result.md` (or a linked file) as Markdown; a URL goes to the browser (`open_url`).
- **Copy:** writes the hand-off's command (else its text) to the clipboard. Nothing is run.
- **Spaces:** picking a space in the sidebar while the board shows switches the main stack to its terminal; clicking Board switches back. `side` (`layout.toggle:side`) opens the active tab's terminal beside the board.
- **Keys** (once you click the board): `j`/`k` or arrows move, `⏎` Go to agent, `o` result.md, `c` copy the first hand-off, `f` Focus, Esc closes Focus or the peek, `r` reads now.
- **Commands** (for `keys.json` or `herdr-app do`): `coord-board.focus`, `.unfocus`, `.next`, `.prev`, `.go`, `.result`, `.copy`, `.close`, `.refresh`. They reach the board only while it shows. To get back to the board from a key, bind `layout.select {"stack": "main", "child": "board"}`.
- **Settings:** `local.json` beside the installed mod: `{"coord": "/path/to/coord", "home": "/a/coord/home", "python": "python3"}`. Without it: `coord` and `python3` from PATH, `$COORD_HOME` or `~/.local/share/coord`.

## Built from

- **`layouts/coord-board.json`:** Slate's colours and pane frame, `titlebar: none`, fonts JetBrains Mono. A `column` root holds:
  - `top`: 38px, `window_drag`, the mod with part `top`.
  - `body`: a row holding:
    - `sidebar`: a 220px `column` (min 44, max 480, chrome background) holding the shipped `spaces` mod.
    - `main`: a `stack` with `active: "board"`; children `board` (the mod, part `board`) and `work` (`"tab": "active"`).
    - `peek`: the mod, part `peek`, 620px (min 360, max 1000), `hidden: true`.
    - `focus-term`: `{ "agent": "focused" }`, 640px, `hidden: true` (kept for a coord whose workers run in herdr-core; unused today).
    - `side`: `{ "tab": "active" }` with the work pane's frame, 640px, `hidden: true`.
  - `bottom`: 24px, part `bottom`.
- **`mods/coord-board/main.js`:** one mod for all four parts.
  - The board part runs `snapshot.py`, keeps the cards, and writes `shared("coord-board.counts")`, which the top and bottom parts draw. It writes `coord-board.peek` (what the peek shows) and shows/hides the `peek` block; it also writes `coord-board.view`, `.left` and `.focus` as the reference board does.
  - The peek part reads `coord-board.peek` and runs `coord peek` or `readTextFile`, only while its block shows.
  - Herdr functions: `exec` (`python3 snapshot.py`, `coord peek`, `stat`, `sh` for `$COORD_HOME`), `readTextFile`, `watchFolder`, `knownAgents` (the Claude icon), `spaces`, `layout`, `shared`/`setShared`, `nextCommand`, `run` (`layout.show`/`hide`/`select`, `tab.select`), `checking`; `cx.write_to_clipboard`, `cx.open_url`; `TextView.markdown`.
- **`mods/coord-board/snapshot.py`:** stdlib Python; prints one JSON object (`cards` with their column and mark, `counts`, `validated_week`, `error`). Tests: `tests/test_snapshot.py`.
- **`mods/coord-board/spinner.svg`:** a ring arc.
- **`install.sh`:** copies the layout, the mod's files and `preview.png` into `~/.config/herdr-app`; refuses to replace a different existing file unless `--force`.

## Watch out

- **The workers aren't in herdr-core.** coord launches them in the Herdr TUI, so `terminals()`/`agents()` don't list them and `agent.focus` can't show them: hence the peek. Answering a dialog happens in the TUI or through the coordinator.
- **`watchFolder` can't watch the coord home** (over 4096 directories: every task's `tmp`). Don't watch a task folder either (its `tmp` can be huge); the 2s `stat` poll on four files is the change signal.
- **`readTextFile` stops at 1 MiB** and `registry.json` is bigger: that's one reason the registry is read by `snapshot.py` (via `exec`, 8 MiB output) and not by the mod.
- **`coord status` without `--no-sync` writes the registry.** The board always passes `--no-sync`; it never runs `coord set`, `close`, `cleanup`, `prompt` or `todo done`.
- **A `TextView` needs a definite box.** Inside an `overflow_y_scrollbar` column it lays out at zero height and shows nothing; give it `size_full()` in a `flex_1().min_h(0)` box and let it scroll itself (`scrollable(true)`).
- **Two layout rows need a plain flex row** (`div().flex().flex_row()`): the today strip and the columns. `h_flex` centres its children and gives the card lists no height.
- **Mods have no `setTimeout`.** The peek loads on a 400ms check that runs nothing until the pick changes.
- **The layout remembers shown blocks across reloads.** The board hides `peek` and `focus-term` when it starts.
- **`ctrl-shift-l` cycles every layout** (`main → coord-board → terminals → win98`); from the board it takes three presses to reach `main`. `herdr-app do layout.switch '{"name":"main"}'` goes straight back.
- **Many hand-offs.** NEEDS YOU lists every open todo's task; with dozens open the column is long. `coord todo done <n>` (in the coordinator) clears them.

## Done when

1. `herdr-app check ~/.config/herdr-app/mods/coord-board` passes, and `uv run --frozen pytest herdr/coord-board/tests` passes.
2. `herdr-app do layout.switch '{"name":"coord-board"}'` shows the board; its WORKING and READY TO LAND match `coord status` (running tasks; `ready_for_review` plus validated tasks whose worker isn't closed), and NEEDS YOU holds the tasks with open `coord todo list` items.
3. `coord-board.next` onto a live worker, then `coord-board.go`, shows its screen in the peek with the TUI pane named; `coord-board.result` on a READY card shows its `result.md` rendered.
4. `coord-board.focus` fades everything but NEEDS YOU; `coord-board.unfocus` brings it back.
5. The status bar shows `coord read HH:MM · poll` and, with coord unreachable (e.g. `local.json` `{"coord": "/nonexistent"}`), the error in red.
6. `layout.switch {name: "main"}` (or `ctrl-shift-l` three times) brings the person's layout back, unchanged.
