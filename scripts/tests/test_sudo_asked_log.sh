#!/bin/bash
# Checks that the sudo() wrapper in scripts/lib/sudo_no_prompt.sh notes the caller
# in .start_cache/sudo-asked.log when sudo would ask, and stays silent for sudo -n.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_LIB="$HERE/../lib/sudo_no_prompt.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/scripts/lib" "$T/bin"
cp "$SRC_LIB" "$T/scripts/lib/sudo_no_prompt.sh"
# Fake sudo: no cached credentials (-n fails), anything else succeeds.
cat > "$T/bin/sudo" <<'FAKE'
#!/bin/bash
[ "$1" = "-n" ] && exit 1
exit 0
FAKE
chmod +x "$T/bin/sudo"
export PATH="$T/bin:$PATH"
unset GUAARDVARK_PROGRESS_FILE
# shellcheck disable=SC1091
source "$T/scripts/lib/sudo_no_prompt.sh"

LOG="$T/.start_cache/sudo-asked.log"
fail() { echo "FAIL: $1"; exit 1; }

sudo -n true 2>/dev/null
[ ! -e "$LOG" ] || fail "sudo -n wrote a log line"

CALL_LINE=$((LINENO + 1))
sudo apt-get install x || fail "wrapper changed the exit code"
[ -f "$LOG" ] || fail "no log written"
[ "$(wc -l < "$LOG")" = 1 ] || fail "expected one line, got: $(cat "$LOG")"
grep -q "| ${BASH_SOURCE[0]}:${CALL_LINE} | apt-get install x\$" "$LOG" \
    || fail "log line does not name this file and line ${CALL_LINE}: $(cat "$LOG")"

sudo -n apt-get install y 2>/dev/null
[ "$(wc -l < "$LOG")" = 1 ] || fail "sudo -n apt-get added a line"
echo "PASS"
