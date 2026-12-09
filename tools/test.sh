#!/bin/sh
# Run pytest locally, or on a remote machine with Python >= 3.13 when tools/.test-host holds user@host.
set -e
cd "$(dirname "$0")/.."
[ -f tools/.test-host ] || exec .venv/bin/pytest -q "$@"
HOST=$(cat tools/.test-host)
rsync -a --delete --exclude .venv --exclude .git --exclude __pycache__ ./ $HOST:Progetti/pygmy-ha/
ssh -o BatchMode=yes $HOST 'test -x ~/Progetti/pygmy-ha/.venv/bin/pytest' \
  || { echo "tools/test.sh: ~/Progetti/pygmy-ha/.venv missing on $HOST (create it with Python 3.13 and requirements_test.txt)" >&2; exit 1; }
args=""
for a in "$@"; do args="$args $(printf "%s" "$a" | sed "s/'/'\\\\''/g; s/^/'/; s/$/'/")"; done
ssh -o BatchMode=yes $HOST "cd ~/Progetti/pygmy-ha && .venv/bin/pytest -q $args"
