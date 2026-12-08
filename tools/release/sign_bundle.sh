#!/usr/bin/env bash
# Sign a built bundle: tools/release/sign_bundle.sh [BUNDLE_DIR] [--release VERSION]
# With --release, also packs it as quiet-source-tails-VERSION.tar.gz (next to
# the bundle folder) and signs that, ready to upload to a GitHub release.
# Signs SHA256SUMS, which lists every file's checksum, so the signature covers
# the whole bundle. GPG asks for the signing key's password.
set -euo pipefail
APP="$(cd "$(dirname "$0")/../.." && pwd)"
B="$HOME/quiet-source-tails"; VERSION=""
while [ $# -gt 0 ]; do
  case "$1" in
    --release) VERSION="${2:?--release needs a version, e.g. v0.1.0}"; shift 2 ;;
    *) B="$1"; shift ;;
  esac
done
B="${B%/}"
FPR="$(cat "$APP/keys/release-signing-key.fingerprint" 2>/dev/null || true)"
[ -n "$FPR" ] || { echo "No signing key yet: run tools/release/create_signing_key.sh" >&2; exit 1; }
[ -f "$B/SHA256SUMS" ] || { echo "$B has no SHA256SUMS: is it a bundle?" >&2; exit 1; }
(cd "$B" && sha256sum --quiet -c SHA256SUMS) || { echo "Bundle doesn't match its checksums" >&2; exit 1; }
# Not --batch: GPG must be able to ask for the key's password.
export GPG_TTY="${GPG_TTY:-$(tty 2>/dev/null || true)}"
rm -f "$B/SHA256SUMS.asc"
gpg --yes --local-user "$FPR" --armor --detach-sign -o "$B/SHA256SUMS.asc" "$B/SHA256SUMS" \
  || { echo "Signing failed: see GPG's message above." >&2; exit 1; }
gpg --verify "$B/SHA256SUMS.asc" "$B/SHA256SUMS"
echo "Signed: $B/SHA256SUMS.asc (key $FPR)"

if [ -n "$VERSION" ]; then
  [ -d "$B/models/manifests" ] && find "$B/models/manifests" -type f | grep -q . \
    && { echo "This bundle contains models; a GitHub release bundle must not (2 GB file limit)." >&2; exit 1; }
  ARCHIVE="$(dirname "$B")/quiet-source-tails-$VERSION.tar.gz"
  tar -C "$(dirname "$B")" --owner=0 --group=0 --numeric-owner \
      --transform "s|^$(basename "$B")|quiet-source-tails|" -czf "$ARCHIVE" "$(basename "$B")"
  gpg --yes --local-user "$FPR" --armor --detach-sign -o "$ARCHIVE.asc" "$ARCHIVE"
  gpg --verify "$ARCHIVE.asc" "$ARCHIVE"
  ls -lh "$ARCHIVE" "$ARCHIVE.asc"
  echo "Upload both files to the GitHub release $VERSION."
fi

