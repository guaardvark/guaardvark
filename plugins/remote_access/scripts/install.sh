#!/usr/bin/env bash
# Download Tailscale's static programs from pkgs.tailscale.com into the data folder and verify them.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$REMOTE_ROOT"
exec "$PY" -m gvremote.install
