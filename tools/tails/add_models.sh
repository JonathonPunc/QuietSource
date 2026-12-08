#!/usr/bin/env bash
# Add AI models to a Quiet Source bundle, on your normal Linux computer.
#
# The release bundle on GitHub comes without models (they're too big for
# GitHub's file limit). Download them once with Ollama on your normal
# computer, then copy them into the bundle with this script:
#
#   ollama pull qwen3:8b && ollama pull nomic-embed-text
#   bash add_models.sh qwen3:8b nomic-embed-text
#
# Run it from inside the bundle folder (or pass QS_BUNDLE=/path/to/bundle).
# Use qwen3:4b instead of qwen3:8b for computers with less than 16 GB of RAM.
# Always include nomic-embed-text.
#
# Model files are named after their own SHA-256 checksum; this script and the
# installer check every file against its name, so a damaged copy is caught.
set -euo pipefail

BUNDLE="${QS_BUNDLE:-$(cd "$(dirname "$0")" && pwd)}"
[ $# -gt 0 ] || set -- qwen3:8b nomic-embed-text

SRC="${OLLAMA_MODELS:-}"
if [ -z "$SRC" ]; then
  for d in /usr/share/ollama/.ollama/models "$HOME/.ollama/models"; do
    [ -d "$d/manifests" ] && { SRC="$d"; break; }
  done
fi
[ -n "$SRC" ] || { echo "Can't find Ollama's models folder. Set OLLAMA_MODELS=/path." >&2; exit 1; }

python3 - "$SRC" "$BUNDLE/models" "$@" <<'EOF'
import hashlib, json, shutil, sys
from pathlib import Path

src, dst, names = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


for name in names:
    model, _, tag = name.partition(":")
    tag = tag or "latest"
    mf = src / "manifests" / "registry.ollama.ai" / "library" / model / tag
    if not mf.exists():
        sys.exit(f"{name} isn't downloaded yet. Run: ollama pull {name}")
    out_mf = dst / mf.relative_to(src)
    out_mf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mf, out_mf)
    m = json.loads(mf.read_text())
    for layer in [m["config"], *m["layers"]]:
        digest = layer["digest"]  # "sha256:<hex>"
        blob = digest.replace(":", "-")
        target = dst / "blobs" / blob
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(src / "blobs" / blob, target)
        if sha256(target) != digest.split(":", 1)[1]:
            target.unlink()
            sys.exit(f"{name}: a model file is damaged ({blob}). Run ollama pull {name} again.")
    print(f"  added {name}")
EOF
echo "Models added to $BUNDLE/models. Now copy the whole bundle folder to your Tails stick."
