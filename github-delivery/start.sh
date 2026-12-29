#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo 'Run python3.12 scripts/setup_env.py --model first.' >&2
  exit 1
fi
exec .venv/bin/python -B -X utf8 src/app.py --open "$@"
