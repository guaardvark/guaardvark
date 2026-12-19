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
# Chat, the code agent and the swarm reach zg through its entry in
# mcp_servers.json. Add it when there is none, so Install alone connects it; an
# entry already there keeps its settings. zvec-grep 0.3 takes its commands as
# options, so an entry from the older example (`zg server --stdio`) is fixed.
CFG="${GUAARDVARK_MCP_CONFIG_FILE:-$PROJECT_ROOT/data/config/mcp_servers.json}"
python3 - "$CFG" "$PLUGIN_ROOT/mcp_servers.example.json" <<'PY' || echo "Could not update $CFG; copy the entry from plugins/zvec_grep/mcp_servers.example.json"
import json, os, sys
path, example = sys.argv[1:3]
cfg = {}
if os.path.exists(path):
    with open(path) as f:
        cfg = json.load(f)
servers = cfg["mcpServers"] if isinstance(cfg.get("mcpServers"), dict) else cfg
entry = servers.get("zvec_grep")
changed = False
if entry is None:
    with open(example) as f:
        servers["zvec_grep"] = json.load(f)["zvec_grep"]
    changed = True
elif isinstance(entry, dict):
    for key, at in (("args", 0), ("command", 1)):
        seq = entry.get(key)
        if isinstance(seq, list) and len(seq) > at and seq[at] == "server":
            seq[at] = "--server"
            changed = True
if changed:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    print("Connected zvec_grep in", path)
PY
# The first index of this checkout, on the CPU (about a minute). Without it
# code search stays a literal search. Incremental when one exists.
echo "Building the code search index of $PROJECT_ROOT ..."
bash "$SCRIPT_DIR/index.sh" "$PROJECT_ROOT" || echo "The index was not built; build it from the System Map page."
echo "zvec-grep $("$ZG" --version) ready. Index another checkout with scripts/index.sh <path>."
