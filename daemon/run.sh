#!/usr/bin/env bash
# Start the laptop side. Extra args are passed through, e.g.  ./run.sh --aspect 16:10
exec python3 "$(dirname "$0")/phonetablet.py" "$@"
