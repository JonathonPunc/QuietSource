#!/usr/bin/env bash
# Install Quiet Source on Tails from an offline bundle.
# Run from the bundle folder, in Tails, with Persistent Storage unlocked:
#   bash install.sh
# Installs into ~/Persistent/QuietSource. Downloads nothing.
set -euo pipefail

BUNDLE="$(cd "$(dirname "$0")" && pwd)"
PERSIST="$HOME/Persistent"
DEST="${QS_INSTALL_DIR:-$PERSIST/QuietSource}"
DOTFILES="/live/persistence/TailsData_unlocked/dotfiles"

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- checks
if [ -z "${QS_INSTALL_DIR:-}" ]; then
  [ -d "$PERSIST" ] && [ -w "$PERSIST" ] || die "Persistent Storage isn't unlocked. \
Restart Tails, unlock it at the Welcome Screen, and run this again."
fi

say "Checking the bundle isn't damaged"
(cd "$BUNDLE" && sha256sum --quiet -c SHA256SUMS) || die "Checksums don't match: \
the bundle was damaged or changed while copying. Copy it again."

say "Checking the bundle's signature"
# The checksums above only catch copying errors: someone who altered the
# bundle could update them too. The signature proves who made it, but only if
# you imported the public key from somewhere OTHER than this bundle and
# checked its fingerprint (TAILS.md, step 6).
UNVERIFIED="Set QS_ALLOW_UNVERIFIED=1 to install anyway, only if you know why."
if [ -f "$BUNDLE/SHA256SUMS.asc" ]; then
  status="$(cd "$BUNDLE" && gpg --status-fd 1 --verify SHA256SUMS.asc SHA256SUMS 2>/dev/null || true)"
  if grep -q '^\[GNUPG:\] BADSIG' <<<"$status"; then
    die "The signature does NOT match. This bundle was changed after it was signed. Don't install it."
  elif grep -q '^\[GNUPG:\] VALIDSIG' <<<"$status"; then
    fpr="$(awk '/^\[GNUPG:\] VALIDSIG/ {print $3; exit}' <<<"$status")"
    echo "Signed by key $fpr"
    echo "Make sure this matches the fingerprint published by the project."
  elif [ "${QS_ALLOW_UNVERIFIED:-}" = 1 ]; then
    echo "WARNING: can't check the signature (signing key not imported). Continuing as asked."
  else
    die "Can't check the signature: import the project's public key first (TAILS.md, step 6). $UNVERIFIED"
  fi
elif [ "${QS_ALLOW_UNVERIFIED:-}" = 1 ]; then
  echo "WARNING: this bundle isn't signed. Continuing as asked."
else
  die "This bundle isn't signed, so there's no way to tell who made it. $UNVERIFIED"
fi

say "Checking the AI models"
# Release bundles come without models (GitHub's file limit); they're added
# on a normal computer with add_models.sh. Model files are named after their
# own SHA-256, so any not covered by the signed checksums are checked here.
if ! find "$BUNDLE/models/manifests" -type f 2>/dev/null | grep -q .; then
  cat >&2 <<EOF2

STOPPED: This bundle has no AI models yet.

On your normal Linux computer (not Tails), with Ollama installed:
  ollama pull qwen3:8b && ollama pull nomic-embed-text
  bash add_models.sh qwen3:8b nomic-embed-text
(run add_models.sh from inside this bundle folder; use qwen3:4b instead of
qwen3:8b if the Tails computer has less than 16 GB of RAM). Then copy the
bundle to Tails again and run this installer.
EOF2
  exit 1
fi
for blob in "$BUNDLE"/models/blobs/sha256-*; do
  [ -e "$blob" ] || continue
  rel="./models/blobs/$(basename "$blob")"
  grep -q " $rel\$" "$BUNDLE/SHA256SUMS" && continue  # already checked and signed
  want="${blob##*/sha256-}"
  [ "$(sha256sum "$blob" | cut -d' ' -f1)" = "$want" ] \
    || die "A model file is damaged ($(basename "$blob")). Run add_models.sh again."
done

missing=()
python3 -c 'import venv, ensurepip' 2>/dev/null || missing+=(python3-venv)
python3 -c 'import gi; gi.require_version("WebKit2", "4.1")' 2>/dev/null \
  || missing+=(gir1.2-webkit2-4.1)
python3 -c 'import gi' 2>/dev/null || missing+=(python3-gi)
if [ ${#missing[@]} -gt 0 ]; then
  cat >&2 <<EOF

STOPPED: Tails needs these packages first: ${missing[*]}

1. Restart Tails. On the Welcome Screen, click + under "Additional Settings",
   choose "Administration Password", and set one.
2. Connect to Tor, open a Terminal, and run:
     sudo apt update && sudo apt install ${missing[*]}
3. When Tails asks whether to install them every time, choose "Install Every Time".
4. Run this installer again.
EOF
  exit 1
fi
PYV="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
[ "$PYV" = "3.13" ] || echo "Note: this Tails has Python $PYV; the bundle was built for 3.13."

mkdir -p "$DEST"
chmod 700 "$DEST"

# ------------------------------------------------------------------- app
say "Installing the app"
rm -rf "$DEST/app.new"
cp -r "$BUNDLE/app" "$DEST/app.new"
python3 -m venv "$DEST/app.new/.venv"
"$DEST/app.new/.venv/bin/pip" install -q --no-index --find-links "$BUNDLE/wheels/app" \
  -r "$DEST/app.new/requirements.txt"
SITE="$("$DEST/app.new/.venv/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
GI="$(python3 -c 'import gi, os; print(os.path.dirname(gi.__file__))')"
ln -sfn "$GI" "$SITE/gi"

if [ -f "$BUNDLE/searxng/VERSION" ]; then
  say "Installing the private search engine (SearXNG)"
  mkdir -p "$DEST/app.new/.searxng"
  cp -r "$BUNDLE/searxng" "$DEST/app.new/.searxng/src"
  cp "$BUNDLE/searxng/VERSION" "$DEST/app.new/.searxng/VERSION"
  python3 -m venv "$DEST/app.new/.searxng/venv"
  "$DEST/app.new/.searxng/venv/bin/pip" install -q --no-index \
    --find-links "$BUNDLE/wheels/searxng" setuptools wheel
  "$DEST/app.new/.searxng/venv/bin/pip" install -q --no-index \
    --find-links "$BUNDLE/wheels/searxng" -r "$DEST/app.new/.searxng/src/requirements.txt"
  # SearXNG runs straight from its source folder (the app sets PYTHONPATH).
fi
rm -rf "$DEST/app.old"
[ -d "$DEST/app" ] && mv "$DEST/app" "$DEST/app.old"
mv "$DEST/app.new" "$DEST/app"
rm -rf "$DEST/app.old"

# ---------------------------------------------------------------- ollama
say "Installing Ollama and the models"
rm -rf "$DEST/ollama"
cp -r "$BUNDLE/ollama" "$DEST/ollama"
mkdir -p "$DEST/ollama-models"
cp -r --update=none "$BUNDLE/models/." "$DEST/ollama-models/"

# -------------------------------------------------------------- launcher
say "Creating the launcher"
cat > "$DEST/start.sh" <<'EOF'
#!/usr/bin/env bash
# Start Ollama (offline, local only) if needed, then the app.
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
export OLLAMA_MODELS="$DIR/ollama-models" OLLAMA_HOST="127.0.0.1:11434" OLLAMA_NO_CLOUD=1
# Tails keeps everything in RAM. One request at a time, and the model's
# working memory (KV cache) at 8-bit with flash attention: about 1.5 GB less
# for qwen3:8b at a 16k context, with no visible change in output.
export OLLAMA_NUM_PARALLEL=1 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
if ! curl -s -m 2 --noproxy '*' "http://$OLLAMA_HOST/api/tags" >/dev/null 2>&1; then
  "$DIR/ollama/bin/ollama" serve >/dev/null 2>&1 &
  for _ in $(seq 1 60); do
    curl -s -m 2 --noproxy '*' "http://$OLLAMA_HOST/api/tags" >/dev/null 2>&1 && break
    sleep 1
  done
fi
cd "$DIR/app" && exec .venv/bin/python -m quietsource gui
EOF
chmod +x "$DEST/start.sh"
cp "$DEST/app/assets/icon.svg" "$DEST/icon.svg"
DESKTOP="[Desktop Entry]
Type=Application
Name=Quiet Source
Comment=Private research assistant (local AI, Tor, encrypted)
Exec=$DEST/start.sh
Icon=$DEST/icon.svg
Terminal=false
Categories=Office;"
mkdir -p "$HOME/.local/share/applications"
printf '%s\n' "$DESKTOP" > "$HOME/.local/share/applications/quiet-source.desktop"
if [ -d "$DOTFILES" ] && [ -w "$DOTFILES" ]; then
  mkdir -p "$DOTFILES/.local/share/applications"
  printf '%s\n' "$DESKTOP" > "$DOTFILES/.local/share/applications/quiet-source.desktop"
  MENU_NOTE="It will be in the Applications menu every time you start Tails."
else
  MENU_NOTE="It's in the Applications menu for this session. To keep it there, turn on the
\"Dotfiles\" feature in Persistent Storage settings and run this installer again."
fi

cat <<EOF

Installed in $DEST

Start it from Apps → Office → Quiet Source, or run:
  $DEST/start.sh
$MENU_NOTE

Your encrypted vault will be at $DEST/vault.
EOF
