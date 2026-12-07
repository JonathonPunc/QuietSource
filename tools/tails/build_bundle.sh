#!/usr/bin/env bash
# Build an offline bundle of Quiet Source for Tails.
# Run this on your normal Linux computer. Copy the resulting folder onto your
# Tails USB stick's Persistent Storage, then run install.sh from it in Tails.
# Nothing in the bundle needs to be downloaded on Tails.
#
#   tools/tails/build_bundle.sh [OUTPUT_DIR] [MODEL ...]
#   e.g. tools/tails/build_bundle.sh ~/ar-tails qwen3:8b nomic-embed-text
set -euo pipefail

APP="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$HOME/quiet-source-tails}"
shift || true
MODELS=("$@")
[ ${#MODELS[@]} -eq 0 ] && MODELS=(qwen3:8b nomic-embed-text)
PY_TAILS="${QS_BUNDLE_PYTHON:-3.13}"   # Tails 7.x = Debian 13 "Trixie" = Python 3.13
CP_ABI="cp${PY_TAILS/./}"
OLLAMA_MODELS_DIR="${OLLAMA_MODELS:-/usr/share/ollama/.ollama/models}"
PIP="$APP/.venv/bin/pip"
PLAT=(--platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64
      --platform manylinux2014_x86_64 --platform linux_x86_64
      --python-version "$PY_TAILS" --implementation cp --abi "$CP_ABI" --abi abi3 --abi none)

say() { printf '\n== %s\n' "$*"; }

if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then
  echo "Output folder $OUT isn't empty. Choose another, or delete it first." >&2
  exit 1
fi
if [ -z "${QS_BUNDLE_WORKTREE:-}" ] && [ -n "$(git -C "$APP" status --porcelain)" ]; then
  echo "Note: the bundle contains the last commit; uncommitted changes are NOT included." >&2
fi
mkdir -p "$OUT"/{app,wheels/app,wheels/searxng,searxng,ollama,models}

if [ -n "${QS_BUNDLE_WORKTREE:-}" ]; then  # testing only: include uncommitted files
  say "App code (working folder, uncommitted changes included)"
  (cd "$APP" && git ls-files -co --exclude-standard -z | xargs -0 tar -c) | tar -x -C "$OUT/app"
else
  say "App code ($(git -C "$APP" rev-parse --short HEAD))"
  git -C "$APP" archive HEAD | tar -x -C "$OUT/app"
fi

wheels_for() {  # $1 = pip of an environment, $2 = destination
  local pins fail=()
  pins="$(mktemp)"
  "$1" freeze --exclude-editable | grep -v '^-e ' > "$pins"
  printf 'setuptools\nwheel\n' >> "$pins"
  while read -r pin; do
    [ -z "$pin" ] && continue
    "$PIP" download -q --no-deps "$pin" --dest "$2" --only-binary=:all: "${PLAT[@]}" \
      >/dev/null 2>&1 || fail+=("$pin")
  done < "$pins"
  for pin in "${fail[@]}"; do  # no ready-made package: build it (must be pure Python)
    "$PIP" wheel -q --no-deps "$pin" -w "$2" >/dev/null
  done
  rm -f "$pins"
  # Every package must run on Tails' Python: pure Python, stable ABI, or built for it.
  local bad
  bad="$(find "$2" -name '*.whl' ! -name '*-none-any.whl' ! -name '*-abi3-*.whl' \
         ! -name "*-${CP_ABI}-${CP_ABI}-*.whl" ! -name '*-py3-none-*.whl' -printf '%f\n')"
  if [ -n "$bad" ]; then
    echo "ERROR: these packages don't match Python $PY_TAILS:" >&2
    echo "$bad" >&2
    exit 1
  fi
  echo "$(ls "$2" | wc -l) packages"
}

say "Python packages for Tails (Python $PY_TAILS)"
wheels_for "$PIP" "$OUT/wheels/app"

if [ -x "$APP/.searxng/venv/bin/pip" ]; then
  say "Private search engine (SearXNG)"
  PIN="$(sed -n 's/^PIN="\([0-9a-f]*\)".*/\1/p' "$APP/tools/install_searxng.sh")"
  [ "$(git -C "$APP/.searxng/src" rev-parse HEAD)" = "$PIN" ] || {
    echo "Your SearXNG isn't the pinned version; run tools/install_searxng.sh first." >&2; exit 1; }
  git -C "$APP/.searxng/src" archive HEAD | tar -x -C "$OUT/searxng"
  cp "$APP/.searxng/VERSION" "$OUT/searxng/VERSION"
  wheels_for "$APP/.searxng/venv/bin/pip" "$OUT/wheels/searxng"
else
  echo "SearXNG isn't installed here (tools/install_searxng.sh); the bundle will use DuckDuckGo."
fi

say "Ollama (processor + Vulkan only; GPU vendor libraries don't work on Tails)"
OBIN="$(command -v ollama)"
OLIB="$(dirname "$(dirname "$(readlink -f "$OBIN")")")/lib/ollama"
mkdir -p "$OUT/ollama/bin" "$OUT/ollama/lib/ollama"
cp "$(readlink -f "$OBIN")" "$OUT/ollama/bin/ollama"
find "$OLIB" -maxdepth 1 -type f -exec cp {} "$OUT/ollama/lib/ollama/" \;
find "$OLIB" -maxdepth 1 -type l -exec cp -P {} "$OUT/ollama/lib/ollama/" \;
[ -d "$OLIB/vulkan" ] && cp -r "$OLIB/vulkan" "$OUT/ollama/lib/ollama/"
"$OUT/ollama/bin/ollama" --version 2>/dev/null | tail -1 || true

say "Models: ${MODELS[*]}"
python3 - "$OLLAMA_MODELS_DIR" "$OUT/models" "${MODELS[@]}" <<'EOF'
import json, shutil, sys
from pathlib import Path
src, dst, names = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
for name in names:
    model, _, tag = name.partition(":")
    tag = tag or "latest"
    mf = src / "manifests" / "registry.ollama.ai" / "library" / model / tag
    if not mf.exists():
        sys.exit(f"Model {name} isn't installed here (ollama pull {name})")
    out_mf = dst / mf.relative_to(src)
    out_mf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mf, out_mf)
    m = json.loads(mf.read_text())
    for layer in [m["config"], *m["layers"]]:
        blob = layer["digest"].replace(":", "-")
        (dst / "blobs").mkdir(exist_ok=True)
        if not (dst / "blobs" / blob).exists():
            shutil.copy2(src / "blobs" / blob, dst / "blobs" / blob)
    print(f"  {name}")
EOF

say "Installer and checksums"
cp "$APP/tools/tails/install.sh" "$APP/tools/tails/TAILS.md" "$OUT/"
chmod +x "$OUT/install.sh"
(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
du -sh "$OUT"
echo "Bundle ready: $OUT"
echo "Next: copy this folder into Persistent Storage on your Tails stick, then follow TAILS.md."
