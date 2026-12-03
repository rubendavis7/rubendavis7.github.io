#!/usr/bin/env bash
# Launcher: ./director.sh <command>. (Named director.sh because the folder "director" is the Python package.)
# Runs from YOUR current folder, so relative -p paths and a relative DIRECTOR_HOME mean what you expect.
TOOL="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
PYTHONPATH="$TOOL${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m director "$@"
