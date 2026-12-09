#!/bin/bash
# Start the shared zg daemon on loopback with the two-tool agent surface.
# The MCP client reaches it through `zg --server --stdio` (see
# mcp_servers.example.json); this daemon is what that bootstrap reuses.
set -e
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[ -x "$ZG" ] || { echo "zvec-grep is not installed; run scripts/setup.sh (the plugin's Install) first"; exit 1; }
if "$ZG" --server status --check-ready >/dev/null 2>&1; then
    echo "zvec-grep server already running on $LISTEN"
    exit 0
fi
# `zg --server on` gives the detached daemon only 10 s and then exits non-zero,
# though the daemon keeps starting. While the rest of the app boots on a
# loaded box that is routinely too short, so its verdict is not final here:
# the loop below waits on the daemon itself.
"$ZG" --server on --listen "$LISTEN" --mcp-toolset agent || echo "zvec-grep still starting; waiting for it"
for i in $(seq 1 90); do
    if "$ZG" --server status --check-ready >/dev/null 2>&1; then
        echo "zvec-grep server ready on $LISTEN"
        exit 0
    fi
    sleep 1
done
echo "zvec-grep server did not report ready within 90s"
exit 1
