#!/usr/bin/env bash
# Runs the PC-side converter from any folder: tools/bspconv.sh info /path/to/map.bsp
orig="$PWD"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export BSPCONV_CWD="$orig"
cd "$here" || exit 1
exec python3 -m bspconv "$@"
