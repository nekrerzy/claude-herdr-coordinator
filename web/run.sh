#!/bin/sh
# Start the coord web UI. Run it yourself in a Herdr pane (it needs the Herdr socket), not as a coord worker.
exec python3 "$(dirname "$(readlink -f "$0")")/coord_web/server.py" "$@"
