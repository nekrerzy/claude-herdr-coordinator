#!/usr/bin/env python3
"""Run the UI on fake data: a fake Herdr socket, a fake `coord` and a fixture coord root in a temp folder.

    python3 web/tests/demo.py [--port 24302]

Nothing real is read or touched (no Herdr, no coord state, no transcripts), so it is safe to click everything.
The fake Herdr accepts input and the fake coord logs the commands it would have run (see the printed folder).
"""

from __future__ import annotations

import argparse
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

from coord_web.app import Config  # noqa: E402
from coord_web.server import build  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("COORD_PORT_BASE") or 24300) + 2)
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="coord-web-demo-"))
    for k in ("COORD_ROLE", "COORD_TASK", "COORD_HOME", "HERDR_WORKSPACE_ID"):
        os.environ.pop(k, None)
    world = make_world(tmp, lambda k, v: os.environ.__setitem__(k, v))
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
                            "message": {"content": [{"type": "text", "text": f"Live update {n}: still working."}]},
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
