#!/bin/sh
# Start the coord web UI. Run it yourself in a Herdr pane (it needs the Herdr socket), not as a coord worker.
# Same as `coord-web` (scripts/install.sh links it). Not meant to be symlinked: use coord-web for that.
exec python3 "$(dirname "$0")/coord_web/server.py" "$@"
