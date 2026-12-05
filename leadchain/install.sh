#!/bin/sh
# Copy LeadChain into ~/HermesOps/crime-research/leadchain without losing anything:
# every file that would be overwritten is first backed up as name.bak-YYYYMMDD-HHMM.
set -eu
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/HermesOps/crime-research/leadchain}"
STAMP="$(date +%Y%m%d-%H%M)"
PY="${PYTHON:-/opt/homebrew/bin/python3}"
case "$DEST" in /Volumes/Private*) echo "refusing: the Private volume is off limits"; exit 3;; esac
mkdir -p "$DEST"
cd "$SRC"
find . -type f ! -path './.venv/*' ! -path './cases/*' ! -path '*/__pycache__/*' ! -name '*.bak-*' | while read -r f; do
  t="$DEST/${f#./}"
  mkdir -p "$(dirname "$t")"
  if [ -e "$t" ]; then
    if cmp -s "$f" "$t"; then continue; fi
    cp -p "$t" "$t.bak-$STAMP"; echo "backed up ${f#./} -> ${f#./}.bak-$STAMP"
  fi
  cp -p "$f" "$t"
done
mkdir -p "$DEST/cases"
if [ ! -x "$DEST/.venv/bin/python" ]; then "$PY" -m venv "$DEST/.venv"; fi
"$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"
chmod +x "$DEST/lc" "$DEST/leadchain.py" "$DEST/run_acceptance.sh" "$DEST/LeadChain.command" "$DEST"/tools/*.sh "$DEST"/tools/*.py
echo "installed to $DEST — next: cp config.toml.example config.toml and set the LLM endpoint from SPEC-FOR-CLAUDE.md"
