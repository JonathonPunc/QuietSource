#!/usr/bin/env bash
# Create the release signing key (run once, yourself: GPG asks you to choose
# its password, which nobody else should see).
#
# The key's name is a project name, not yours: anyone checking a bundle sees
# it. It can only sign; it expires in 2 years (extend it before then with
#   gpg --quick-set-expire <FINGERPRINT> 2y).
#
# Keep the private key safe: back it up offline (e.g. an encrypted USB stick)
#   gpg --export-secret-keys --armor <FINGERPRINT> > release-key-PRIVATE.asc
# and never put it on a server. Losing it means starting over with a new key;
# someone stealing it could sign fake bundles as you.
set -euo pipefail
APP="$(cd "$(dirname "$0")/../.." && pwd)"
NAME="Quiet Source releases"

if [ -s "$APP/keys/release-signing-key.fingerprint" ]; then
  echo "The project already has a signing key ($(cat "$APP/keys/release-signing-key.fingerprint"))." >&2
  echo "Don't make a second one: testers trust that fingerprint." >&2
  exit 1
fi
if gpg --list-secret-keys "$NAME" >/dev/null 2>&1; then
  echo "A key named \"$NAME\" already exists:" >&2
  gpg --list-secret-keys --fingerprint "$NAME" >&2
  exit 1
fi
gpg --quick-generate-key "$NAME" ed25519 sign 2y
# No early exit in awk: under pipefail that would make gpg fail with SIGPIPE.
FPR="$(gpg --list-secret-keys --with-colons "$NAME" | awk -F: '/^fpr:/ && !f {print $10; f=1}')"
gpg --export --armor "$FPR" > "$APP/keys/release-signing-key.asc"
echo "$FPR" > "$APP/keys/release-signing-key.fingerprint"
cat <<MSG

Signing key created.
  Fingerprint: $FPR
  Public key:  keys/release-signing-key.asc  (safe to share; commit it)

Publish the fingerprint somewhere other than where people download bundles
(e.g. your website AND the GitHub README), so they can check the key is yours.
Now back up the private key (see the top of this script).
MSG
