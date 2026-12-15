# web/ — coord web UI (spike)

`spike/` is a throwaway proof that a browser can view and type into Herdr panes and run a coord action.
Not the product; see the spike's result for the plan.

Run it in a Herdr pane (it needs `HERDR_ENV=1` and the Herdr socket):

```
python3 web/spike/server.py --port 24290 --project coord
```

It prints a login URL with a one-time random token. Open it in a browser on the same machine: it sets an
HttpOnly cookie and every endpoint checks it. The server binds 127.0.0.1 only.

- **New throwaway pane** opens a Herdr tab in a scratch folder; only such panes accept input from the page.
  Every other pane is read-only. Throwaway tabs are closed when the server stops (Ctrl-C).
- **mode**: `poll` repaints the visible screen from `pane.read` whenever the pane's revision changes;
  `observe` relays `herdr terminal session observe` raw output (experimental).
- Dialog buttons send Herdr logical keys (`enter`, `esc`, `up`, `down`, `ctrl+c`) or a digit.
- **Todos**: lists `coord todo list --json`; **Done** runs `coord todo done <n>` for `--project`.

Offline check (fake Herdr socket and fake `coord`, nothing real is touched):

```
python3 web/spike/smoke_test.py 24291
```

Front-end libraries: xterm.js 6.0.0 and addon-fit 0.11.0 from jsDelivr, pinned with SRI hashes.
