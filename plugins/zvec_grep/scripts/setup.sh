#!/bin/bash
# The plugin's Install step. This is the only script that downloads anything:
# the pinned npm package (package-lock.json) and the local embedding model,
# fetched once into cache/models. Nothing here runs at startup.
set -e
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 22 ]; then
    echo "zvec-grep needs Node.js 22 or newer (found: $(node -v 2>/dev/null || echo none))"
    exit 1
fi
cd "$PLUGIN_ROOT"
echo "Installing @zvec/zvec-grep (pinned by package-lock.json)..."
npm ci --no-audit --no-fund
echo "Fetching the local embedding model $ZVEC_GREP_EMBEDDING into $ZVEC_GREP_MODEL_CACHE ..."
SEED="$(mktemp -d)"; trap 'rm -rf "$SEED"' EXIT
echo "def seed(): return 1" > "$SEED/seed.py"
"$ZG" --index "$SEED" --embedding "$ZVEC_GREP_EMBEDDING" --device "$ZVEC_GREP_DEVICE" --model-cache "$ZVEC_GREP_MODEL_CACHE" --mode direct >/dev/null
"$ZG" --index "$SEED" --drop --mode direct >/dev/null 2>&1 || true
# zvec-grep 0.3 takes its commands as options, so an MCP entry copied from the
# older example (`zg server --stdio`) is refused. Rewrite that one entry.
CFG="$PROJECT_ROOT/data/config/mcp_servers.json"
if [ -f "$CFG" ]; then
    python3 - "$CFG" <<'PY' || echo "Could not update $CFG; take the command from mcp_servers.example.json"
import json, sys
path = sys.argv[1]
with open(path) as f:
    cfg = json.load(f)
entry = (cfg.get("mcpServers") or cfg).get("zvec_grep")
changed = False
if isinstance(entry, dict):
    for key, at in (("args", 0), ("command", 1)):
        seq = entry.get(key)
        if isinstance(seq, list) and len(seq) > at and seq[at] == "server":
            seq[at] = "--server"
            changed = True
if changed:
    with open(path, "w") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    print("Updated the zvec_grep entry in", path)
PY
fi
echo "zvec-grep $("$ZG" --version) ready. Index a checkout with scripts/index.sh <path>."
