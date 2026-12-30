#!/usr/bin/env bash
# JMAK HF — Linux launcher
cd "$(dirname "$0")" || exit 1

PY=""
for cand in ".venv/bin/python" "$(command -v python3)" "$(command -v python)"; do
  if [ -x "$cand" ] || command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done

if [ -z "$PY" ]; then
  echo "JMAK HF: Python 3 was not found. Install it with your package manager"
  echo "(sudo apt install python3 python3-venv python3-pip) and try again."
  exit 1
fi

exec "$PY" run.py "$@"
