#!/bin/sh
# Sync the repo to the Mac mini and run pytest there (iMac has no Python >= 3.13).
set -e
cd "$(dirname "$0")/.."
HOST=DEAFCHIPS@mac-mini
rsync -a --delete --exclude .venv --exclude .git --exclude __pycache__ ./ $HOST:Progetti/pygmy-ha/
ssh -o BatchMode=yes $HOST 'test -x ~/Progetti/pygmy-ha/.venv/bin/pytest' \
  || { echo "tools/test.sh: ~/Progetti/pygmy-ha/.venv missing on mac-mini (create it with Python 3.13 and requirements_test.txt)" >&2; exit 1; }
args=""
for a in "$@"; do args="$args $(printf "%s" "$a" | sed "s/'/'\\\\''/g; s/^/'/; s/$/'/")"; done
ssh -o BatchMode=yes $HOST "cd ~/Progetti/pygmy-ha && .venv/bin/pytest -q $args"
