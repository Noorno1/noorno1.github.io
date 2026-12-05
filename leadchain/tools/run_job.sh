#!/bin/bash
# Run a LeadChain .job file (the Hermes queue format) by hand: ./tools/run_job.sh path/to/x.job
# Reads only the known KEY=VALUE lines; nothing in the file is evaluated except PRE, CMD and POST,
# which must start with ./lc or ./.venv/bin/python tools/ (anything else is refused).
set -u
JOB="${1:?usage: run_job.sh file.job}"
get() { sed -n "s/^$1=//p" "$JOB" | head -1; }
WORKDIR="$(get WORKDIR)"; PRE="$(get PRE)"; CMD="$(get CMD)"; POST="$(get POST)"; TIMEOUT_S="$(get TIMEOUT_S)"
safe() { case "$1" in ""|"./lc "*|"./.venv/bin/python tools/"*) return 0;; *) echo "refused: $1" >&2; return 1;; esac; }
safe "$PRE" && safe "$CMD" && safe "$POST" || exit 3
case "$CMD" in *";"*|*"&"*|*"|"*|*'`'*|*'$('*) echo "refused: shell metacharacters in CMD" >&2; exit 3;; esac
cd "${WORKDIR/#\~/$HOME}" || exit 5
T=""; command -v timeout >/dev/null && T="timeout ${TIMEOUT_S:-7200}"; command -v gtimeout >/dev/null && T="gtimeout ${TIMEOUT_S:-7200}"
if [ -n "$PRE" ]; then $PRE || exit 4; fi
$T $CMD; CODE=$?
[ "$CODE" -eq 124 ] && { echo "job timed out after ${TIMEOUT_S}s (partial results are saved)" >&2; CODE=5; }
[ -n "$POST" ] && $POST
exit $CODE
