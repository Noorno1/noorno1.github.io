#!/bin/bash
# Make LeadChain a standalone git repository, with its history, outside the GitHub Pages site.
#   ./tools/export_standalone.sh [DEST]     (default DEST: ~/HermesOps/crime-research/leadchain-repo)
# Nothing is deleted: the Pages repository keeps its copy (its _config.yml stops Pages publishing it).
# Then, to put it on GitHub as a PRIVATE repository:
#   cd DEST && gh repo create leadchain --private --source . --push
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TOP="$(git -C "$HERE" rev-parse --show-toplevel)"
PREFIX="$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$HERE" "$TOP")"
DEST="${1:-$HOME/HermesOps/crime-research/leadchain-repo}"
if [ -e "$DEST" ]; then echo "$DEST already exists; choose another folder (nothing was changed)." >&2; exit 1; fi
BRANCH="leadchain-standalone-$(date +%Y%m%d-%H%M)"
if [ "$PREFIX" = "." ]; then
  git clone --no-local "$TOP" "$DEST"
else
  git -C "$TOP" subtree split --prefix="$PREFIX" -b "$BRANCH"
  git init -q "$DEST"
  git -C "$DEST" pull -q "$TOP" "$BRANCH"
  git -C "$DEST" branch -M main
fi
echo "Standalone LeadChain repository: $DEST (cases/ and config.toml stay out of git via .gitignore)."
echo "Install from it with: $DEST/install.sh"
