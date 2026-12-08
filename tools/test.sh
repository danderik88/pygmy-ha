#!/bin/sh
# Sync the repo to the Mac mini and run pytest there (iMac has no Python >= 3.13).
set -e
cd "$(dirname "$0")/.."
rsync -a --delete --exclude .venv --exclude .git --exclude __pycache__ ./ DEAFCHIPS@mac-mini:Progetti/pygmy-ha/
ssh -o BatchMode=yes DEAFCHIPS@mac-mini "cd ~/Progetti/pygmy-ha && .venv/bin/pytest -q $*"
