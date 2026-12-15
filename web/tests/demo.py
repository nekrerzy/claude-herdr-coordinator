#!/usr/bin/env python3
"""Run the UI on fake data: a fake Herdr socket, a fake `coord` and a fixture coord root in a temp folder.

    python3 web/tests/demo.py [--port 24302]

Nothing real is read or touched (no Herdr, no coord state, no transcripts), so it is safe to click everything.
The fake Herdr accepts input and the fake coord logs the commands it would have run (see the printed folder).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from fakes import FakeHerdr, jl, make_world  # noqa: E402

from coord_web import transcript  # noqa: E402
from coord_web.app import Config  # noqa: E402
from coord_web.server import build  # noqa: E402

RICH = """## Status of **web-ui-v1**

| Task | State | Notes |
|---|---|---|
| web-ui-v1 | `validated` | chat follow-up running in `/home/x/.coord-worktrees/ai-pro/web-ui-v1/web/coord_web/static` |
| docs | planned | — |

- [x] Markdown rendering
- [ ] Scroll behaviour

```bash
uv run pytest -q web/tests && ruff check web/
```

```python
def hello(name: str) -> str:
    return f"hi {name}"
```

```hcl
resource "azurerm_resource_group" "rg" {
  name     = "rg-${var.env}"
  location = "eastus2"
}
```

See https://example.com/a/very/long/url/that/should/wrap/inside/the/bubble/without/overflowing/anything?x=1 and
[a doc](https://example.com/docs). Untrusted text stays inert: <script>alert(1)</script>
<img src=x onerror=alert(2)> [bad](javascript:alert(3)) ![remote](https://example.com/cat.png)

> A quote with `inline code`.
"""


def history(n: int) -> list[dict]:
    rows = []
    for i in range(n):
        rows.append({"type": "user", "uuid": f"h-u{i}", "message": {"content": f"Old question {i}: what is next?"}})
        rows.append(
            {
                "type": "assistant",
                "uuid": f"h-a{i}",
                "message": {
                    "content": [
                        {"type": "text", "text": f"Old answer {i}. Checked *the ledger*; nothing new."},
                        {"type": "tool_use", "id": f"h-t{i}", "name": "Bash", "input": {"command": f"coord show t{i}"}},
                    ]
                },
            }
        )
        rows.append(
            {
                "type": "user",
                "uuid": f"h-r{i}",
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": f"h-t{i}", "content": json.dumps({"task": f"t{i}"})}
                    ]
                },
            }
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("COORD_PORT_BASE") or 24300) + 2)
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="coord-web-demo-"))
    for k in ("COORD_ROLE", "COORD_TASK", "COORD_HOME", "HERDR_WORKSPACE_ID"):
        os.environ.pop(k, None)
    world = make_world(tmp, lambda k, v: os.environ.__setitem__(k, v))
    # a long history before the fixture rows, and small windows, so "load older" is easy to try
    world.transcript.write_text(jl(*history(150)) + world.transcript.read_text())
    with open(world.transcript, "a") as fh:
        fh.write(jl({"type": "assistant", "uuid": "rich", "message": {"content": [{"type": "text", "text": RICH}]}}))
    transcript.TAIL_BYTES, transcript.PAGE_BYTES = 12_000, 15_000
    herdr = FakeHerdr()
    cfg = Config(
        root=tmp / "coord",
        socket=herdr.address,
        claude_projects=tmp / "claude" / "projects",
        coord_bin=str(tmp / "bin" / "coord"),
        coordinator_bin=str(tmp / "bin" / "coord-coordinator"),
        port=args.port,
        herdr_bin="/bin/false",  # observe is not faked: the terminal falls back to poll mode
    )
    srv, app, auth = build(cfg)
    print(f"demo data in {tmp}\nlogin: http://127.0.0.1:{args.port}/login?token={auth.login_token}", flush=True)

    def chatter() -> None:  # the coordinator "answers" every few seconds, so the chat shows live updates
        n = 0
        while True:
            time.sleep(6)
            n += 1
            with open(world.transcript, "a") as fh:
                fh.write(
                    jl(
                        {
                            "type": "assistant",
                            "uuid": f"demo-{n}",
                            "message": {
                                "content": [
                                    {"type": "text", "text": f"Live update {n}: still **working**, see `step {n}`."}
                                ]
                            },
                        }
                    )
                )

    threading.Thread(target=chatter, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
