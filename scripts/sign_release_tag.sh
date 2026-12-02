#!/usr/bin/env bash
# Create the signed tag for the version in VERSION, with the release key.
#
#   scripts/sign_release_tag.sh [--key <private key or key handle file>]
#
# The release key is separate from the key that pushes. Its public half must
# already be listed in packaging/release-signers on the commit being tagged;
# installs check every update against the list they already have. The key is
# named by --key, by GUAARDVARK_RELEASE_KEY, or by
# `git config guaardvark.releaseKey <path>`. With a hardware key this asks for
# a touch (and its PIN, if the key was made with verify-required).
#
# The tag is verified with the same code the updater runs before this prints
# the push command. A tag that does not verify is deleted again.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SIGNERS="$ROOT/packaging/release-signers"
KEY="${GUAARDVARK_RELEASE_KEY:-$(git -C "$ROOT" config --get guaardvark.releaseKey || true)}"
[ "${1:-}" = "--key" ] && KEY="${2:-}"

die() { echo "sign_release_tag: $*" >&2; exit 1; }

[ -n "$KEY" ] || die "no release key named. Pass --key <file> or run: git config guaardvark.releaseKey <file>"
KEY="${KEY/#\~/$HOME}"
[ -f "$KEY" ] || die "release key file not found: $KEY"
PUB="${KEY%.pub}.pub"
[ -f "$PUB" ] || die "public half not found beside the key: $PUB"

VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION")"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "VERSION is '$VERSION', not X.Y.Z"
TAG="v$VERSION"

grep -Eq '^guaardvark-release[, ]' "$SIGNERS" 2>/dev/null \
    || die "packaging/release-signers lists no release key yet (see CONTRIBUTING.md, Releasing)"
grep -qF "$(awk '{print $2}' "$PUB")" "$SIGNERS" \
    || die "the public half of $KEY is not listed in packaging/release-signers"
git -C "$ROOT" diff --quiet HEAD -- VERSION packaging/release-signers \
    || die "VERSION or packaging/release-signers has uncommitted changes"
git -C "$ROOT" rev-parse -q --verify "refs/tags/$TAG" >/dev/null \
    && die "$TAG already exists. Release tags are never moved or re-signed."

git -C "$ROOT" -c gpg.format=ssh -c user.signingKey="$KEY" tag -s -m "$TAG" "$TAG"

if ! python3 "$ROOT/backend/utils/release_verify.py" "$ROOT" "refs/tags/$TAG" "$TAG"; then
    git -C "$ROOT" tag -d "$TAG" >/dev/null
    die "$TAG did not verify against packaging/release-signers and was deleted"
fi
echo "Signed and verified. scripts/release.py pushes it together with main; never push the tag or main alone."
