#!/usr/bin/env bash
# Installs the coord-board layout and mod into the Herdr app's home (~/.config/herdr-app, or $HERDR_APP_HOME).
# Copies layouts/coord-board.json, mods/coord-board/* and preview.png (into the mod folder). Refuses to overwrite an
# existing file with different contents unless --force is given. Never touches any other file there.
set -euo pipefail
src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
force=0
[[ "${1:-}" == "--force" ]] && force=1

[[ -d "$dest" ]] || { echo "install: $dest not found (is the Herdr app installed?)" >&2; exit 1; }

pairs=("$src/layouts/coord-board.json" "$dest/layouts/coord-board.json")
for f in "$src"/mods/coord-board/*; do
  [[ -f "$f" ]] || continue  # files only (no __pycache__)
  pairs+=("$f" "$dest/mods/coord-board/$(basename "$f")")
done
[[ -f "$src/preview.png" ]] && pairs+=("$src/preview.png" "$dest/mods/coord-board/preview.png")

clash=0
for ((i = 0; i < ${#pairs[@]}; i += 2)); do
  from="${pairs[i]}" to="${pairs[i + 1]}"
  if [[ -e "$to" ]] && ! cmp -s "$from" "$to"; then
    echo "install: $to exists and differs" >&2
    clash=1
  fi
done
if ((clash && !force)); then
  echo "install: nothing copied; re-run with --force to replace those files" >&2
  exit 1
fi

mkdir -p "$dest/layouts" "$dest/mods/coord-board"
for ((i = 0; i < ${#pairs[@]}; i += 2)); do
  from="${pairs[i]}" to="${pairs[i + 1]}"
  if cmp -s "$from" "$to" 2>/dev/null; then continue; fi
  cp "$from" "$to"
  echo "installed $to"
done
echo "check: herdr-app check $dest/mods/coord-board"
echo "show:  herdr-app do layout.switch '{\"name\":\"coord-board\"}'   (ctrl-shift-l switches back)"
