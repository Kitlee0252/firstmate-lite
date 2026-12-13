#!/bin/sh
# Offline test suite: python3 stdlib unittest + shell syntax + node (if present). No Orca, no model calls.
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
for f in "$root/bin/fml" "$root/install.sh"; do sh -n "$f"; done
python3 -B -m unittest discover -s "$here" -t "$here" "$@"
if command -v node >/dev/null 2>&1; then
  node --test "$root/orca-plugin/fml-button/buttons.test.mjs"
else
  echo "node not found: skipping orca-plugin test"
fi
