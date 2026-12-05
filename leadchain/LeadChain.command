#!/bin/bash
# LeadChain: double-click to run a criminal-record lookup and open the case file.
# macOS. First run installs LeadChain into ~/HermesOps/crime-research/leadchain (backs up, never deletes).
# For testing without dialogs, set LC_NAME, LC_DOB, LC_LOCATION (and LC_NO_DIALOG=1).

HERE="$(cd "$(dirname "$0")" && pwd)"
APP="${LEADCHAIN_HOME:-$HOME/HermesOps/crime-research/leadchain}"

ask() {  # ask "Question" "default"  -> prints the answer; exits if Cancel is pressed
  if [ -n "$LC_NO_DIALOG" ] || ! command -v osascript >/dev/null 2>&1; then
    printf '%s' "$2"; return 0
  fi
  osascript - "$1" "$2" <<'OSA' || exit 0
on run argv
  set r to display dialog (item 1 of argv) default answer (item 2 of argv) with title "LeadChain" buttons {"Cancel", "Continue"} default button "Continue"
  return text returned of r
end run
OSA
}

say_done() {
  if [ -z "$LC_NO_DIALOG" ] && command -v osascript >/dev/null 2>&1; then
    osascript -e "display notification \"$1\" with title \"LeadChain\"" >/dev/null 2>&1
  fi
  echo "$1"
}

# 1. Install on first run (or when this copy is newer)
if [ ! -x "$APP/.venv/bin/python" ] || [ "$HERE/dossier.py" -nt "$APP/dossier.py" ]; then
  if [ -x "$HERE/install.sh" ] && [ "$HERE" != "$APP" ]; then
    echo "Installing LeadChain into $APP (existing files are backed up first)…"
    "$HERE/install.sh" "$APP" || { echo "Install failed. See the messages above."; read -r -p "Press Return to close."; exit 1; }
  fi
fi
cd "$APP" 2>/dev/null || cd "$HERE" || exit 1

# 2. Ask for the person
NAME="${LC_NAME:-$(ask "Full name of the person to look up:" "")}"
[ -z "$NAME" ] && { echo "No name given."; exit 0; }
DOB="${LC_DOB-$(ask "Date of birth (YYYY-MM-DD), or leave blank.
A date of birth or age rules out people with the same name." "")}"
LOC="${LC_LOCATION-$(ask "City and country, or leave blank:" "")}"

ARGS=(lookup --name "$NAME")
[ -n "$DOB" ] && ARGS+=(--dob "$DOB")
[ -n "$LOC" ] && ARGS+=(--location "$LOC")
[ -f config.toml ] || ARGS+=(--no-llm)   # no local LLM configured yet: use plain-code heuristics

# 3. Run
echo "Searching public records for $NAME… (this can take a few minutes)"
./lc "${ARGS[@]}"
CODE=$?
SLUG="$(.venv/bin/python -c 'import sys; from store import slugify; print(slugify(sys.argv[1]) + "-record")' "$NAME")"
DIR="$(.venv/bin/python -c 'import config; print(config.CASES_DIR)')/$SLUG"

# 4. Open the results
if [ -f "$DIR/dossier.pdf" ]; then
  command -v open >/dev/null 2>&1 && open "$DIR/dossier.pdf" "$DIR/graph.html"
  say_done "Case file ready: $DIR/dossier.pdf"
else
  echo "No case file was written (exit code $CODE). See the messages above."
fi
[ -z "$LC_NO_DIALOG" ] && read -r -p "Press Return to close this window."
exit $CODE
