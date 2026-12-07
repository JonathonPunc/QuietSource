#!/usr/bin/env bash
# Install a private SearXNG (metasearch engine) for Quiet Source.
# No Docker, no root. It is never left running: the app starts it inside the
# research sandbox for each run, where it can only reach the internet via Tor.
set -euo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${QS_SEARXNG_DIR:-$APP/.searxng}"
REPO="https://github.com/searxng/searxng.git"
# Pinned to a reviewed commit, so every install gets exactly the same code.
# To upgrade: review the changes since this commit, test (engines over Tor,
# tests/test_relevance.py), then change the hash here deliberately.
PIN="c6ee3e9fd0235004a694e63720efc869bb1e3594"  # 2026-11-21, tested with this app

mkdir -p "$DEST"
if [ ! -d "$DEST/src/.git" ]; then
  echo "Downloading SearXNG source…"
  git init -q "$DEST/src"
  git -C "$DEST/src" remote add origin "$REPO"
fi
echo "Fetching the pinned SearXNG version ($(echo "$PIN" | cut -c1-10))…"
git -C "$DEST/src" fetch -q --depth 1 origin "$PIN"
git -C "$DEST/src" checkout -q --detach "$PIN"
[ "$(git -C "$DEST/src" rev-parse HEAD)" = "$PIN" ] || { echo "SearXNG isn't at the pinned commit" >&2; exit 1; }
git -C "$DEST/src" rev-parse HEAD > "$DEST/VERSION"

echo "Creating SearXNG's own Python environment…"
python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q --upgrade pip setuptools wheel
"$DEST/venv/bin/pip" install -q -r "$DEST/src/requirements.txt"
"$DEST/venv/bin/pip" install -q --no-build-isolation -e "$DEST/src"

"$DEST/venv/bin/python" -c "import searx.webapp" && echo "SearXNG installed at $DEST ($(cut -c1-10 "$DEST/VERSION"))"
