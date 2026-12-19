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
grep -q "| ${BASH_SOURCE[0]}:${CALL_LINE} | apt-get\$" "$LOG" \
    || fail "log line does not name this file and line ${CALL_LINE}: $(cat "$LOG")"

sudo -n apt-get install y 2>/dev/null
[ "$(wc -l < "$LOG")" = 1 ] || fail "sudo -n apt-get added a line"
sudo -nS true 2>/dev/null
sudo -u postgres -n psql 2>/dev/null
[ "$(wc -l < "$LOG")" = 1 ] || fail "-nS or -u postgres -n added a line"

PIN_LINE=$((LINENO + 1))
sudo -p "enter pin" apt-get install z || fail "wrapper changed the exit code"
[ "$(wc -l < "$LOG")" = 2 ] || fail "sudo -p did not log: $(cat "$LOG")"
tail -n 1 "$LOG" | grep -q "| ${BASH_SOURCE[0]}:${PIN_LINE} | apt-get\$" \
    || fail "bad -p log line: $(tail -n 1 "$LOG")"

# Arguments, including a password inside a psql -c string, are never logged.
SECRET_LINE=$((LINENO + 1))
sudo -u postgres psql -c "ALTER USER gv WITH PASSWORD 'secret'" || fail "wrapper changed the exit code"
! grep -q secret "$LOG" || fail "a password reached the log: $(cat "$LOG")"
tail -n 1 "$LOG" | grep -q "| ${BASH_SOURCE[0]}:${SECRET_LINE} | psql\$" \
    || fail "bad psql log line: $(tail -n 1 "$LOG")"
echo "PASS"
