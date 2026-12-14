#!/usr/bin/env bash
# Creates a Google Play upload key and the untracked keystore.properties that release builds read.
#
# Usage: tools/make_upload_key.sh [KEYSTORE_PATH]
#   KEYSTORE_PATH defaults to ~/.android-keys/guaardvark-mobile-upload.jks, outside the repository.
#   Set GX_KEY_DNAME to change the certificate's subject (default "CN=Guaardvark Mobile upload key").
#
# The password is random, stored only in keystore.properties (mode 600) next to settings.gradle.kts.
# Back up the keystore and keystore.properties together, somewhere other than this clone. With Play
# App Signing, Google keeps the key that signs what users install; a lost upload key can be reset
# from Play Console, but a release cannot be uploaded until it is.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
props="$here/keystore.properties"
store="${1:-$HOME/.android-keys/guaardvark-mobile-upload.jks}"
alias_name="upload"
dname="${GX_KEY_DNAME:-CN=Guaardvark Mobile upload key}"

command -v keytool >/dev/null || { echo "keytool not found: install a JDK (17 or newer)" >&2; exit 1; }
[[ -e "$props" ]] && { echo "$props already exists; move it away first" >&2; exit 1; }
[[ -e "$store" ]] && { echo "$store already exists; pass another path" >&2; exit 1; }
case "$store" in "$here"/*) echo "Keep the keystore outside the repository: $store" >&2; exit 1 ;; esac

mkdir -p "$(dirname "$store")"
chmod 700 "$(dirname "$store")"
# PKCS12 uses one password for the store and the key. keytool reads it from the environment
# (-storepass:env), never from its command line, which other users of this computer can list.
password="$(head -c 32 /dev/urandom | base64 | tr -d '/+=\n' | head -c 32)"
export GX_UPLOAD_PASS="$password"

keytool -genkeypair -v -storetype PKCS12 -keystore "$store" -alias "$alias_name" \
  -keyalg RSA -keysize 4096 -validity 10000 -dname "$dname" \
  -storepass:env GX_UPLOAD_PASS -keypass:env GX_UPLOAD_PASS >/dev/null 2>&1
chmod 600 "$store"

umask 077
cat > "$props" <<EOF
storeFile=$store
storePassword=$password
keyAlias=$alias_name
keyPassword=$password
EOF

echo "Upload key: $store"
echo "Signing settings: $props (untracked; never commit it)"
echo "Certificate fingerprint (Play Console asks for it when you register or reset an upload key):"
keytool -list -v -keystore "$store" -alias "$alias_name" -storepass:env GX_UPLOAD_PASS | grep -E 'SHA256:'
unset GX_UPLOAD_PASS
