#!/usr/bin/env bash
# Sign a built bundle: tools/release/sign_bundle.sh [BUNDLE_DIR]
# Signs SHA256SUMS, which lists every file's checksum, so the signature covers
# the whole bundle. GPG asks for the signing key's password.
set -euo pipefail
APP="$(cd "$(dirname "$0")/../.." && pwd)"
B="${1:-$HOME/quiet-source-tails}"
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
