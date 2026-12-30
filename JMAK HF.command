#!/usr/bin/env bash
# JMAK HF — macOS launcher (double-click this file in Finder)
cd "$(dirname "$0")" || exit 1

PY=""
for cand in ".venv/bin/python" "/Library/Frameworks/Python.framework/Versions/Current/bin/python3" "$(command -v python3)"; do
  if [ -x "$cand" ] || command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done

if [ -z "$PY" ]; then
  echo "JMAK HF: Python 3 was not found."
  echo "Install it from https://www.python.org/downloads/ and run this file again."
  read -r -p "Press Return to close…" _
  exit 1
fi

echo "Starting JMAK HF with $PY …"
"$PY" run.py
status=$?
if [ $status -ne 0 ]; then
  echo
  echo "JMAK HF exited with status $status."
  read -r -p "Press Return to close…" _
fi
