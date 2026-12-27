#!/bin/bash
# start_postgres.sh - auto-provision a local PostgreSQL database for development
#
# First run:  Installs PG, creates user/db, enables auto-start (needs sudo once)
# After that: Detects PG is running and connection works — no sudo needed

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$SCRIPT_DIR/.env"

# shellcheck source=scripts/lib/terminal_ui.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/scripts/lib/terminal_ui.sh"
# shellcheck source=scripts/lib/apt_install.sh
. "$SCRIPT_DIR/scripts/lib/apt_install.sh"
# shellcheck source=scripts/lib/sudo_no_prompt.sh
. "$SCRIPT_DIR/scripts/lib/sudo_no_prompt.sh"   # sudo never prompts under the desktop app
# Started by start.sh (GV_START_CONTEXT=1), installs follow Network Access the way
# start.sh's own do. Run by hand, this script installs what it needs.
if [ "${GV_START_CONTEXT:-0}" = 1 ]; then
  # shellcheck source=scripts/lib/network_access.sh
  . "$SCRIPT_DIR/scripts/lib/network_access.sh"
fi
may_download() { ! declare -F gv_may_download >/dev/null 2>&1 || gv_may_download "$1"; }

command_exists() { command -v "$1" >/dev/null 2>&1; }

# Check for --skip-postgres flag
SKIP_POSTGRES=false
for arg in "$@"; do
  case "$arg" in
    --skip-postgres|--skip-pg) SKIP_POSTGRES=true ;;
  esac
done

# Allow environment variable override
if [ "$GUAARDVARK_SKIP_POSTGRES" = "1" ] || [ "$GUAARDVARK_SKIP_POSTGRES" = "true" ]; then
  SKIP_POSTGRES=true
fi

# Handle skip request early
if [ "$SKIP_POSTGRES" = true ]; then
  vader_warn "PostgreSQL setup skipped (--skip-postgres or GUAARDVARK_SKIP_POSTGRES=1)"
  vader_info "Make sure GUAARDVARK_DB_HOST points to your external database"
  vader_info "Or set DATABASE_URL directly in your .env file"
  exit 0
fi

# Enhanced error diagnostics
diagnose_postgres_error() {
  local error_msg="$1"
  
  # Check for port conflict
  if echo "$error_msg" | grep -qi "port"; then
    if command_exists netstat; then
      if netstat -tuln 2>/dev/null | grep -q ":${PG_PORT} "; then
        vader_error "Port ${PG_PORT} is already in use!"
        vader_info "Solutions:"
        vader_info "  1. Check if PostgreSQL is already running: pg_isready"
        vader_info "  2. Stop existing PostgreSQL: sudo systemctl stop postgresql"
        vader_info "  3. Change port in postgresql.conf (port = 5433)"
        vader_info "  4. Use --skip-postgres if you use external PostgreSQL"
        return 0
      fi
    fi
  fi
  
  # Check for permission issues
  if echo "$error_msg" | grep -qiE "permission|denied|owner"; then
    vader_error "PostgreSQL permission error detected!"
    vader_info "Solutions:"
    vader_info "  1. Check data directory: ls -la /var/lib/postgresql/"
    vader_info "  2. Fix ownership: sudo chown -R postgres:postgres /var/lib/postgresql/"
    vader_info "  3. Check pg_hba.conf for authentication settings"
    return 0
  fi
  
  # Check for service not running
  if echo "$error_msg" | grep -qiE "failed|error|could not connect"; then
    vader_error "PostgreSQL service failed to start!"
    vader_info "Diagnostic steps:"
    vader_info "  1. Check status: sudo systemctl status postgresql"
    vader_info "  2. View logs: sudo journalctl -u postgresql -n 50"
    vader_info "  3. Try manual start: pg_ctl -D /var/lib/postgresql/data start"
    vader_info "  4. Initialize if new: pg_ctl -D /var/lib/postgresql/data initdb"
    return 0
  fi
  
  return 1
}

# Stock first-run values. When DATABASE_URL is set — in the environment (start.sh
# sources .env) or in .env itself — its role, database, host and port replace
# them: the URL is the source of truth. A fork with its own role on the same
# box (a client vertical next to the engine) must never be "repaired" into the
# stock role: doing so rotated a shared role's password and pointed one install
# at the other's database (2026-08-29). Such a role is verified, never created
# or reset here — provision it yourself or run with --skip-postgres.
PG_USER="guaardvark"
PG_DB="guaardvark"
PG_HOST="localhost"
PG_PORT="5432"
STOCK_ROLE=1
# shellcheck source=scripts/lib/pg_url.sh
. "$SCRIPT_DIR/scripts/lib/pg_url.sh"
_configured_url="${DATABASE_URL:-}"
if [ -z "$_configured_url" ] && [ -f "$ENV_FILE" ]; then
  _configured_url=$(grep -E '^DATABASE_URL=' "$ENV_FILE" | tail -1 | sed 's/^DATABASE_URL=//; s/^"//; s/"$//')
fi
if [ -n "$_configured_url" ] && pg_url_parse "$_configured_url"; then
  PG_USER=$(pg_url_decode "$PG_URL_USER")
  PG_DB=$(pg_url_decode "$PG_URL_DB")
  [ -n "$PG_URL_HOST" ] && PG_HOST=$(pg_url_decode "$PG_URL_HOST")
  [ -n "$PG_URL_PORT" ] && PG_PORT="$PG_URL_PORT"
  if [ "$PG_USER" != "guaardvark" ] || [ "$PG_DB" != "guaardvark" ]; then
    STOCK_ROLE=0
  fi
fi

refuse_reprovision() {
  if pg_isready -h "$PG_HOST" -p "$PG_PORT" >/dev/null 2>&1; then
    vader_error "DATABASE_URL names role '${PG_USER}' and database '${PG_DB}', and the connection failed."
    vader_error "Not re-provisioning: that would reset that role's password and rewrite DATABASE_URL to the stock role."
    vader_info "Fix the password in .env, create the role and database yourself, or start with --skip-postgres."
  else
    vader_error "DATABASE_URL names role '${PG_USER}' and database '${PG_DB}', and PostgreSQL is not answering on ${PG_HOST}:${PG_PORT}."
    vader_info "Start it (for example: sudo systemctl start postgresql) and re-run, or start with --skip-postgres."
  fi
  exit 1
}

# ─── pgvector ─────────────────────────────────────────────────────────────────
# The knowledge index keeps its vectors in PostgreSQL through the `vector`
# extension. A stock `postgresql` install does not carry it (Debian/Ubuntu ship
# it as postgresql-<major>-pgvector) and CREATE EXTENSION needs a superuser,
# which the app role deliberately is not. So both steps live here, next to the
# role and database they serve, rather than surfacing as "extension vector is
# not available" the first time a document is indexed.

pg_superuser_psql() {  # psql as the bootstrap superuser; args pass through
  if [ "$(uname -s)" = "Darwin" ]; then
    psql "$@"
  else
    sudo -u postgres psql "$@"
  fi
}

# Readable by any role, so the no-sudo fast path can check without prompting.
vector_extension_ready_as_app() {  # $1 = app password
  [ "$(PGPASSWORD="$1" psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -tAc \
      "SELECT 1 FROM pg_extension WHERE extname='vector';" 2>/dev/null)" = "1" ]
}

# Also readable by any role: whether the package is installed for the RUNNING
# server, and which major it is. Separates "install the package" from "only a
# superuser can enable it", which are different instructions.
vector_extension_available_as_app() {  # $1 = app password
  [ "$(PGPASSWORD="$1" psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -tAc \
      "SELECT 1 FROM pg_available_extensions WHERE name='vector';" 2>/dev/null)" = "1" ]
}

running_pg_major() {  # $1 = app password; empty when unreachable
  PGPASSWORD="$1" psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -tAc \
    "SHOW server_version;" 2>/dev/null | sed -E 's/^([0-9]+).*/\1/'
}

# Homebrew's pgvector formula is built only for the postgresql majors it depends
# on (17 and 18 at the time of writing), while this script installs postgresql@16
# and adopts whatever formula is already present. On a box serving a major the
# formula does not cover, `brew install pgvector` succeeds and CREATE EXTENSION
# still fails with "could not open extension control file". So after the formula
# the running server is checked for vector.control, and when it is missing the
# extension is built from source against that server's pg_config. Homebrew's
# prefix is user-owned, so the install needs no sudo. The version matches the
# Homebrew formula so both paths land the same release.
PGVECTOR_VERSION="v0.8.6"

macos_pg_config() {  # $1 = running server major (may be empty); prints its pg_config
  local major="$1" formula prefix
  for formula in "${major:+postgresql@${major}}" "${PG_FORMULA:-}" postgresql; do
    [ -n "$formula" ] || continue
    prefix=$(brew --prefix "$formula" 2>/dev/null) || continue
    if [ -x "$prefix/bin/pg_config" ]; then
      echo "$prefix/bin/pg_config"
      return 0
    fi
  done
  command -v pg_config 2>/dev/null
}

pgvector_control_present() {  # $1 = pg_config
  [ -n "$1" ] && [ -f "$("$1" --sharedir 2>/dev/null)/extension/vector.control" ]
}

install_pgvector_homebrew() {
  local major pg_config src
  major=$(running_pg_major "${APP_PASS:-}")
  # The install user is the superuser over the local socket on Homebrew Postgres.
  [ -n "$major" ] || major=$(psql -d "$PG_DB" -tAc "SHOW server_version;" 2>/dev/null | sed -E 's/^([0-9]+).*/\1/')
  pg_config=$(macos_pg_config "$major")
  may_download "pgvector" || return 1
  if command_exists brew && brew install pgvector >/dev/null 2>&1 && pgvector_control_present "$pg_config"; then
    vader_success "pgvector installed via Homebrew."
    return 0
  fi
  if [ -z "$pg_config" ]; then
    vader_warn "Could not find pg_config for the running PostgreSQL${major:+ $major}; run: brew install pgvector"
    return 1
  fi
  if ! command_exists git || ! command_exists make; then
    vader_warn "Homebrew's pgvector does not cover PostgreSQL${major:+ $major}, and building it needs git and make: xcode-select --install, then re-run."
    return 1
  fi
  vader_info "Homebrew's pgvector does not cover PostgreSQL${major:+ $major}; building ${PGVECTOR_VERSION} against ${pg_config}..."
  src=$(mktemp -d 2>/dev/null || echo "${TMPDIR:-/tmp}/pgvector-build.$$")
  if git clone --quiet --depth 1 --branch "$PGVECTOR_VERSION" https://github.com/pgvector/pgvector.git "$src/pgvector" >/dev/null 2>&1 \
     && make -C "$src/pgvector" PG_CONFIG="$pg_config" >/dev/null 2>&1 \
     && make -C "$src/pgvector" install PG_CONFIG="$pg_config" >/dev/null 2>&1 \
     && pgvector_control_present "$pg_config"; then
    rm -rf "$src"
    vader_success "pgvector ${PGVECTOR_VERSION} built for PostgreSQL${major:+ $major}."
    return 0
  fi
  rm -rf "$src"
  vader_warn "pgvector build failed. Build it by hand against the running server, then re-run:"
  vader_info "  git clone --branch ${PGVECTOR_VERSION} https://github.com/pgvector/pgvector.git && cd pgvector"
  vader_info "  make PG_CONFIG=${pg_config} && make install PG_CONFIG=${pg_config}"
  return 1
}

# Fedora calls it pgvector for its default PostgreSQL major and
# postgresql<major>-pgvector for the others (postgresql16-pgvector).
install_pgvector_dnf() {
  local major
  major=$(running_pg_major "${APP_PASS:-}")
  [ -n "$major" ] || major=$(postgres --version 2>/dev/null | sed -nE 's/.* ([0-9]+)[.0-9a-z]*$/\1/p')
  if [ -z "$major" ]; then
    vader_warn "Could not determine the PostgreSQL major version."
    return 1
  fi
  vader_info "Installing pgvector for PostgreSQL ${major}..."
  if gv_sys_install "postgresql-${major}-pgvector" >/dev/null 2>&1; then
    vader_success "pgvector installed."
    return 0
  fi
  if dnf -q repoquery --requires pgvector 2>/dev/null | grep -q "^postgresql${major}-server" \
     && gv_dnf_install pgvector >/dev/null 2>&1; then
    vader_success "pgvector installed."
    return 0
  fi
  vader_warn "No pgvector package for PostgreSQL ${major} in your dnf repositories."
  vader_info "Install it (sudo dnf install pgvector, or postgresql${major}-pgvector), then re-run."
  return 1
}

install_pgvector_package() {
  if [ "$(uname -s)" = "Darwin" ]; then
    install_pgvector_homebrew
    return $?
  fi
  if [ "$(gv_pkg_manager)" = dnf ]; then
    install_pgvector_dnf
    return $?
  fi
  # The running server's major, not the newest one installed on the box: a
  # host with 16 serving and 18 merely installed needs postgresql-16-pgvector.
  local major
  major=$(running_pg_major "${APP_PASS:-}")
  [ -n "$major" ] || major=$(ls /usr/lib/postgresql/ 2>/dev/null | sort -n | tail -1)
  if [ -z "$major" ]; then
    vader_warn "Could not determine the PostgreSQL major version."
    return 1
  fi
  vader_info "Installing pgvector (postgresql-${major}-pgvector)..."
  if gv_apt_install "postgresql-${major}-pgvector" >/dev/null 2>&1; then
    vader_success "pgvector installed."
    return 0
  fi
  vader_warn "postgresql-${major}-pgvector is not in your apt sources."
  vader_info "If your release does not ship it, add the PostgreSQL apt repository first:"
  vader_info "  https://www.postgresql.org/download/linux/ubuntu/"
  vader_info "then: sudo apt-get install -y postgresql-${major}-pgvector"
  return 1
}

# Enable the extension on $PG_DB, installing the package first if it is missing.
# Never fatal: the app starts either way and the knowledge index reports the
# missing extension itself, but the warning here says exactly what to run.
ensure_vector_extension() {  # $1 = app password (optional; enables the no-sudo checks)
  APP_PASS="${1:-}"
  local enable_cmd
  if [ "$(uname -s)" = "Darwin" ]; then
    enable_cmd="psql -d ${PG_DB} -c \"CREATE EXTENSION IF NOT EXISTS vector;\""
  else
    enable_cmd="sudo -u postgres psql -d ${PG_DB} -c \"CREATE EXTENSION IF NOT EXISTS vector;\""
  fi
  if pg_superuser_psql -d "$PG_DB" -c "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null 2>&1; then
    vader_success "pgvector extension ready on '${PG_DB}'."
    return 0
  fi
  # Enabling failed. If the package is already there, the only thing missing
  # is a superuser — say that, rather than sending someone to apt.
  if [ -n "$APP_PASS" ] && vector_extension_available_as_app "$APP_PASS"; then
    vader_warn "pgvector is installed but not enabled on '${PG_DB}', and that needs a superuser (no terminal for sudo here). Run once:"
    vader_info "  $enable_cmd"
    return 1
  fi
  install_pgvector_package || return 1
  if pg_superuser_psql -d "$PG_DB" -c "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null 2>&1; then
    vader_success "pgvector extension ready on '${PG_DB}'."
    return 0
  fi
  vader_warn "Could not enable the vector extension; the knowledge index will not work until it is. Run:"
  vader_info "  $enable_cmd"
  return 1
}

# ─── Fast path: If PG is running and connection works, exit immediately ───────
# This is the common case after first-time setup — no sudo needed.

# Returns 0 if systemd is the actual init system; 1 otherwise.
# `command_exists systemctl` is unreliable — Ubuntu containers, WSL1, and minimal
# images ship the binary without systemd running as PID 1, where every systemctl
# call returns "Failed to connect to bus".
is_systemd_running() {
  [ -d /run/systemd/system ]
}

# Whether the server this install is configured for accepts connections. Asks
# the server itself rather than systemd: on Debian/Ubuntu `postgresql.service`
# is a oneshot wrapper that stays "active (exited)" while the real cluster unit
# (postgresql@<ver>-<cluster>.service) is down.
pg_is_running() {
  command_exists pg_isready && pg_isready -h "$PG_HOST" -p "$PG_PORT" >/dev/null 2>&1
}

pg_host_is_local() {
  case "$PG_HOST" in
    ""|localhost|127.0.0.1|::1|/*) return 0 ;;
    *) return 1 ;;
  esac
}

# The Debian/Ubuntu cluster that listens on $PG_PORT, as "<ver> <name> <logfile>".
# Empty when pg_lsclusters is absent or no cluster uses that port.
pg_local_cluster() {
  command_exists pg_lsclusters || return 0
  pg_lsclusters --no-header 2>/dev/null | awk -v p="$PG_PORT" '$3 == p { print $1, $2, $7; exit }'
}

# Fedora's postgresql-server keeps its cluster in the unit's PGDATA
# (/var/lib/pgsql/data by default) and does not create it on install.
# Prints that directory; fails where postgresql-setup is absent (Debian, Ubuntu).
pg_rpm_datadir() {
  command_exists postgresql-setup || return 1
  local d
  d=$(systemctl show -p Environment --value postgresql.service 2>/dev/null | tr ' ' '\n' | sed -n 's/^PGDATA=//p' | head -1)
  echo "${d:-/var/lib/pgsql/data}"
}

pg_rpm_initdb() {
  local data
  data=$(pg_rpm_datadir) || return 0
  sudo sh -c 'test -f "$1/PG_VERSION"' _ "$data" 2>/dev/null && return 0
  vader_info "Creating the PostgreSQL cluster in ${data} (first run)..."
  if is_systemd_running && command_exists systemctl; then
    sudo postgresql-setup --initdb >/dev/null 2>&1
  else
    sudo -u postgres initdb -D "$data" --auth-local=peer --auth-host=scram-sha-256 >/dev/null 2>&1
  fi || {
    vader_error "Could not create the PostgreSQL cluster in ${data}."
    vader_info "Run: sudo postgresql-setup --initdb"
    return 1
  }
  vader_success "PostgreSQL cluster created in ${data}."
}

# Fedora's initdb leaves TCP logins from localhost at "ident", which refuses the
# app role's password (Debian and Ubuntu default to scram-sha-256). Only lines
# for this role and database are added, ahead of the existing rules; a copy of
# the original is kept next to it.
ensure_pg_password_auth() {
  local hba marker tmp
  pg_rpm_datadir >/dev/null || return 0
  pg_host_is_local || return 0
  hba=$(sudo -u postgres psql -tAc "SHOW hba_file;" 2>/dev/null | head -1)
  [ -n "$hba" ] || return 0
  marker="# Guaardvark: role ${PG_USER} signs in to ${PG_DB} with its password"
  sudo cat "$hba" 2>/dev/null | grep -qF "$marker" && return 0
  sudo cat "$hba" 2>/dev/null | grep -qE '^[[:space:]]*host[[:space:]].*[[:space:]]ident([[:space:]]|$)' || return 0
  tmp=$(mktemp 2>/dev/null) || return 1
  sudo cat "$hba" | awk -v ins="${marker}\nhost    ${PG_DB}    ${PG_USER}    127.0.0.1/32    scram-sha-256\nhost    ${PG_DB}    ${PG_USER}    ::1/128         scram-sha-256" \
    '!done && $0 !~ /^[[:space:]]*(#|$)/ { print ins; done = 1 } { print } END { if (!done) print ins }' > "$tmp"
  if sudo cp -p "$hba" "${hba}.before-guaardvark" && sudo tee "$hba" < "$tmp" >/dev/null \
     && sudo -u postgres psql -tAc "SELECT pg_reload_conf();" >/dev/null 2>&1; then
    vader_success "Password sign-in enabled for '${PG_USER}' on localhost (${hba})."
  else
    vader_warn "Could not update ${hba}; '${PG_USER}' may be refused over TCP (ident auth)."
  fi
  rm -f "$tmp"
}

pg_wait_ready() {  # $1 = seconds
  local i
  for i in $(seq 1 "$1"); do
    pg_is_running && return 0
    sleep 1
  done
  pg_is_running
}

if pg_is_running && { [ -n "$_configured_url" ] || [ -f "$ENV_FILE" ]; }; then
  # The same URL the role/db above came from (environment first, then .env).
  EXISTING_URL="${_configured_url:-$(grep -E '^DATABASE_URL=' "$ENV_FILE" | tail -1 | sed 's/^DATABASE_URL=//')}"
  if [ -n "$EXISTING_URL" ]; then
    # The password may be absent: a trust or peer rule, or ~/.pgpass, lets the
    # role in without one. -w fails instead of prompting when it is needed.
    EXISTING_PASS=""
    pg_url_parse "$EXISTING_URL" && EXISTING_PASS=$(pg_url_decode "$PG_URL_PASS")
    if PGPASSWORD="$EXISTING_PASS" psql -w -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -c "SELECT 1;" >/dev/null 2>&1; then
      if vector_extension_ready_as_app "$EXISTING_PASS"; then
        vader_success "PostgreSQL ready (connection verified)."
      else
        # Installs that predate pgvector provisioning land here once.
        vader_info "PostgreSQL connection verified; pgvector extension missing — enabling it (needs sudo once)."
        ensure_vector_extension "$EXISTING_PASS" || true
      fi
      exit 0
    fi
  fi
fi

# ─── macOS (Homebrew) branch ─────────────────────────────────────────────────
# Homebrew Postgres has no `postgres` OS role and no systemd: the install user IS
# the DB superuser and connects over the local socket without a password. So we do
# NOT use apt-get / systemctl / `sudo -u postgres` here. Fully handles macOS + exits.
if [ "$(uname -s)" = "Darwin" ]; then
  echo ""
  echo -e "  ${VADER_WHITE}${VADER_BOLD}PostgreSQL Setup (macOS / Homebrew)${VADER_RESET}"
  echo -e "  ${VADER_GRAY}─────────────────────────────────────────${VADER_RESET}"

  if ! command_exists brew; then
    vader_error "Homebrew not found. Install from https://brew.sh, then re-run."
    exit 1
  fi

  # Use an already-installed postgresql formula (any version); else install @16.
  PG_FORMULA=$(brew list --formula 2>/dev/null | grep -E '^postgresql(@[0-9.]+)?$' | head -1)
  if [ -z "$PG_FORMULA" ]; then
    vader_info "Installing PostgreSQL via Homebrew (postgresql@16)..."
    if brew install postgresql@16 >/dev/null 2>&1; then
      PG_FORMULA="postgresql@16"
      vader_success "PostgreSQL installed."
    else
      vader_error "brew install postgresql@16 failed. Run it manually, then re-run."
      exit 1
    fi
  fi

  # Versioned formulas (postgresql@16) are keg-only: Homebrew does not link
  # pg_isready and psql into its bin, so put the formula's own bin first.
  PG_BIN="$(brew --prefix "$PG_FORMULA" 2>/dev/null)/bin"
  [ -x "$PG_BIN/pg_isready" ] && PATH="$PG_BIN:$PATH" && export PATH

  # Start via brew services (launchd) and wait for the socket. Idempotent.
  if ! pg_isready -h "$PG_HOST" -p "$PG_PORT" >/dev/null 2>&1; then
    vader_info "Starting PostgreSQL via brew services ($PG_FORMULA)..."
    brew services start "$PG_FORMULA" >/dev/null 2>&1
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      pg_isready -h "$PG_HOST" -p "$PG_PORT" >/dev/null 2>&1 && break
      sleep 1
    done
  fi
  if ! pg_isready -h "$PG_HOST" -p "$PG_PORT" >/dev/null 2>&1; then
    vader_error "PostgreSQL did not come up. Run: brew services start $PG_FORMULA"
    exit 1
  fi
  vader_success "PostgreSQL is running."

  # On Homebrew the current login user is the bootstrap superuser (socket/trust auth).
  [ "$STOCK_ROLE" = 1 ] || refuse_reprovision
  PG_PASS=$(openssl rand -base64 24 | tr -d '/+=' | head -c 32)
  vader_info "Creating/updating PostgreSQL role '${PG_USER}'..."
  if ! psql -d postgres -v ON_ERROR_STOP=1 -c "DO \$\$
BEGIN
  IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${PG_USER}') THEN
    ALTER ROLE ${PG_USER} WITH LOGIN PASSWORD '${PG_PASS}';
  ELSE
    CREATE ROLE ${PG_USER} WITH LOGIN PASSWORD '${PG_PASS}';
  END IF;
END
\$\$;" >/dev/null 2>&1; then
    vader_error "Failed to create/update role '${PG_USER}'. Try connecting with: psql -d postgres"
    exit 1
  fi
  vader_success "PostgreSQL role '${PG_USER}' ready."

  # CREATE DATABASE can't run inside the DO block above — do it separately.
  DB_EXISTS=$(psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${PG_DB}';" 2>/dev/null)
  if [ "$DB_EXISTS" = "1" ]; then
    psql -d postgres -c "ALTER DATABASE ${PG_DB} OWNER TO ${PG_USER};" >/dev/null 2>&1
    vader_success "Database '${PG_DB}' already exists (ownership verified)."
  else
    if psql -d postgres -c "CREATE DATABASE ${PG_DB} OWNER ${PG_USER};" >/dev/null 2>&1; then
      vader_success "Database '${PG_DB}' created."
    else
      vader_error "Failed to create database '${PG_DB}'."
      exit 1
    fi
  fi

  ensure_vector_extension "$PG_PASS" || true

  # Write DATABASE_URL and verify a TCP connection as the app role.
  DATABASE_URL="postgresql://${PG_USER}:${PG_PASS}@${PG_HOST}:${PG_PORT}/${PG_DB}"
  if [ -f "$ENV_FILE" ]; then
    grep -v '^DATABASE_URL=' "$ENV_FILE" > "${ENV_FILE}.tmp" && mv "${ENV_FILE}.tmp" "$ENV_FILE"
  fi
  echo "DATABASE_URL=${DATABASE_URL}" >> "$ENV_FILE"
  chmod 600 "$ENV_FILE" 2>/dev/null

  if PGPASSWORD="$PG_PASS" psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -c "SELECT 1;" >/dev/null 2>&1; then
    vader_success "PostgreSQL connection verified. Database is ready."
    exit 0
  else
    vader_error "Could not connect as '${PG_USER}' over TCP. Check Homebrew pg_hba.conf allows local connections."
    exit 1
  fi
fi

# ─── If we reach here, first-time setup or recovery is needed ─────────────────
# This requires sudo. Explain clearly why.

echo ""
echo -e "  ${VADER_WHITE}${VADER_BOLD}PostgreSQL Setup${VADER_RESET}"
echo -e "  ${VADER_GRAY}─────────────────────────────────────────${VADER_RESET}"

NEEDS_SUDO=false
REASON=""

if ! command_exists psql; then
  NEEDS_SUDO=true
  REASON="install PostgreSQL"
elif ! pg_is_running; then
  NEEDS_SUDO=true
  REASON="start the PostgreSQL service"
else
  # PG is running but connection failed — need to provision user/db
  NEEDS_SUDO=true
  REASON="create the database user and database"
fi

# A role this script did not create is only ever verified (fast path above).
# Refuse here, before any sudo prompt, rather than provisioning around it.
[ "$STOCK_ROLE" = 1 ] || refuse_reprovision

if [ "$NEEDS_SUDO" = true ]; then
  echo -e "  ${VADER_WHITE_DIM}Guaardvark needs your password (one time only) to ${REASON}.${VADER_RESET}"
  echo -e "  ${VADER_GRAY}After this, future launches won't require a password.${VADER_RESET}"
  echo ""

  # Validate sudo access upfront so we get a clean prompt
  # 'sudo -v' insists on a password even under NOPASSWD when another matching
  # rule (e.g. the %sudo group) requires one, and it needs a tty - so it fails in
  # any non-interactive run. Try the passwordless path first, exactly as
  # _linux_sudo_available() in scripts/platform/linux.sh does.
  if ! { sudo -n true 2>/dev/null || sudo -v; }; then
    vader_error "sudo authentication failed. Cannot proceed with PostgreSQL setup."
    vader_warn "Run with: sudo -v && ./start.sh"
    exit 1
  fi
fi

# Capture error from pg_isready for diagnostics
PG_ERROR_MSG=""
if ! pg_is_running; then
  PG_ERROR_MSG=$(pg_isready -h "$PG_HOST" -p "$PG_PORT" 2>&1 || true)
  diagnose_postgres_error "$PG_ERROR_MSG"
fi

# ─── Step 1: Ensure psql is installed ─────────────────────────────────────────

if ! command_exists psql && [ "$(gv_pkg_manager)" = rpm-ostree ]; then
  gv_sys_install postgresql postgresql-contrib
  exit 1
elif ! command_exists psql && [ "$(gv_pkg_manager)" = dnf ]; then
  may_download "PostgreSQL" || exit 1
  vader_info "Installing PostgreSQL..."
  # shellcheck disable=SC2046  # openssl only when missing (minimal images)
  if gv_sys_install postgresql postgresql-contrib $(command_exists openssl || echo openssl) >/dev/null 2>&1; then
    vader_success "PostgreSQL installed."
  else
    vader_error "Failed to install PostgreSQL. Install manually: $(gv_pkg_hint postgresql postgresql-contrib)"
    exit 1
  fi
elif ! command_exists psql; then
  may_download "PostgreSQL" || exit 1
  vader_info "Installing PostgreSQL..."
  sudo apt-get update -qq >/dev/null 2>&1
  if sudo apt-get install -y postgresql postgresql-contrib >/dev/null 2>&1; then
    vader_success "PostgreSQL installed."
  else
    vader_error "Failed to install PostgreSQL. Install manually: sudo apt-get install -y postgresql postgresql-contrib"
    exit 1
  fi
fi

# ─── Step 2: Ensure PostgreSQL service is running + enabled on boot ───────────

# Start the cluster that serves $PG_PORT, not just the wrapper unit: starting an
# already-"active" postgresql.service does nothing for a stopped cluster.
if pg_is_running; then
  vader_success "PostgreSQL is accepting connections on ${PG_HOST}:${PG_PORT}."
elif ! pg_host_is_local; then
  vader_error "PostgreSQL is not answering on ${PG_HOST}:${PG_PORT}, and that host is not this machine."
  vader_info "Start that server, fix DATABASE_URL in .env, or start with --skip-postgres."
  exit 1
else
  read -r PG_CLUSTER_VER PG_CLUSTER_NAME PG_CLUSTER_LOG <<< "$(pg_local_cluster)"
  pg_rpm_initdb || exit 1
  PG_START_WHAT="PostgreSQL"
  PG_STATUS_HINT="sudo systemctl status postgresql"
  if [ -n "$PG_CLUSTER_VER" ] && is_systemd_running && command_exists systemctl; then
    PG_UNIT="postgresql@${PG_CLUSTER_VER}-${PG_CLUSTER_NAME}"
    PG_START_WHAT="PostgreSQL cluster ${PG_CLUSTER_VER}/${PG_CLUSTER_NAME} (${PG_UNIT})"
    PG_STATUS_HINT="sudo systemctl status ${PG_UNIT}"
    vader_info "Starting ${PG_START_WHAT}..."
    sudo systemctl start "$PG_UNIT" >/dev/null 2>&1; PG_START_RC=$?
  elif is_systemd_running && command_exists systemctl; then
    # No Debian cluster tooling, or no cluster on this port: the distro unit.
    vader_info "Starting the PostgreSQL service..."
    sudo systemctl start postgresql >/dev/null 2>&1; PG_START_RC=$?
  elif [ -n "$PG_CLUSTER_VER" ] && command_exists pg_ctlcluster; then
    # No systemd: containers, WSL without systemd, minimal installs.
    PG_START_WHAT="PostgreSQL cluster ${PG_CLUSTER_VER}/${PG_CLUSTER_NAME}"
    PG_STATUS_HINT="pg_lsclusters"
    vader_info "Starting ${PG_START_WHAT} via pg_ctlcluster (no systemd detected)..."
    sudo pg_ctlcluster "$PG_CLUSTER_VER" "$PG_CLUSTER_NAME" start >/dev/null 2>&1; PG_START_RC=$?
  elif PG_RPM_DATA=$(pg_rpm_datadir) && command_exists pg_ctl; then
    # No systemd on Fedora: toolbox, distrobox, containers.
    PG_START_WHAT="PostgreSQL (${PG_RPM_DATA})"
    PG_STATUS_HINT="sudo -u postgres pg_ctl -D ${PG_RPM_DATA} status"
    PG_CLUSTER_LOG="$(dirname "$PG_RPM_DATA")/pg_ctl.log"
    vader_info "Starting ${PG_START_WHAT} via pg_ctl (no systemd detected)..."
    # Its socket directory normally comes from systemd-tmpfiles.
    sudo install -d -o postgres -g postgres -m 0755 /run/postgresql >/dev/null 2>&1
    sudo -u postgres pg_ctl -D "$PG_RPM_DATA" -l "$PG_CLUSTER_LOG" start >/dev/null 2>&1; PG_START_RC=$?
  else
    vader_error "PostgreSQL is not running on ${PG_HOST}:${PG_PORT}, and there is no systemd or Debian cluster on that port to start."
    vader_info "Start PostgreSQL yourself and re-run, or start with --skip-postgres."
    exit 1
  fi

  # A start command that already failed gets a short grace, not the full wait.
  if pg_wait_ready "$([ "$PG_START_RC" = 0 ] && echo 15 || echo 2)"; then
    vader_success "${PG_START_WHAT} started."
  else
    vader_error "${PG_START_WHAT} did not start: nothing answers on ${PG_HOST}:${PG_PORT}."
    vader_info "Status: ${PG_STATUS_HINT}"
    [ -n "$PG_CLUSTER_LOG" ] && vader_info "Server log: ${PG_CLUSTER_LOG}"
    exit 1
  fi
fi

# Enable auto-start on boot so we never need sudo for this again. On Debian/Ubuntu
# the wrapper unit pulls in every cluster whose start.conf says "auto".
if is_systemd_running && command_exists systemctl && pg_host_is_local \
   && ! systemctl is-enabled --quiet postgresql 2>/dev/null; then
  if sudo systemctl enable postgresql >/dev/null 2>&1; then
    vader_success "PostgreSQL enabled to start on boot (no sudo needed next time)."
  fi
fi

# ─── Step 3: Check if existing connection works (may have been fixed by starting PG)

if [ -f "$ENV_FILE" ]; then
  # The same URL the role/db above came from (environment first, then .env).
  EXISTING_URL="${_configured_url:-$(grep -E '^DATABASE_URL=' "$ENV_FILE" | tail -1 | sed 's/^DATABASE_URL=//')}"
  if [ -n "$EXISTING_URL" ]; then
    # The password may be absent: a trust or peer rule, or ~/.pgpass, lets the
    # role in without one. -w fails instead of prompting when it is needed.
    EXISTING_PASS=""
    pg_url_parse "$EXISTING_URL" && EXISTING_PASS=$(pg_url_decode "$PG_URL_PASS")
    if PGPASSWORD="$EXISTING_PASS" psql -w -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -c "SELECT 1;" >/dev/null 2>&1; then
      vader_success "PostgreSQL connection verified (existing DATABASE_URL works)."
      vector_extension_ready_as_app "$EXISTING_PASS" || ensure_vector_extension "$EXISTING_PASS" || true
      exit 0
    else
      [ "$STOCK_ROLE" = 1 ] || refuse_reprovision
      vader_warn "Existing DATABASE_URL does not connect. Re-provisioning..."
    fi
  fi
fi
[ "$STOCK_ROLE" = 1 ] || refuse_reprovision

# ─── Step 4: Generate a random password ───────────────────────────────────────

PG_PASS=$(openssl rand -base64 24 | tr -d '/+=' | head -c 32)
vader_info "Generated random password for PostgreSQL user."

# ─── Step 5: Create or update PostgreSQL user (idempotent) ────────────────────

vader_info "Creating/updating PostgreSQL user '${PG_USER}'..."
sudo -u postgres psql -c "DO \$\$
BEGIN
  IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${PG_USER}') THEN
    ALTER USER ${PG_USER} WITH PASSWORD '${PG_PASS}';
  ELSE
    CREATE USER ${PG_USER} WITH PASSWORD '${PG_PASS}';
  END IF;
END
\$\$;" >/dev/null 2>&1

if [ $? -eq 0 ]; then
  vader_success "PostgreSQL user '${PG_USER}' ready."
else
  vader_error "Failed to create/update PostgreSQL user '${PG_USER}'."
  exit 1
fi

# ─── Step 6: Create database if it doesn't exist (idempotent) ─────────────────

vader_info "Creating database '${PG_DB}' if it does not exist..."
DB_EXISTS=$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='${PG_DB}';" 2>/dev/null)

if [ "$DB_EXISTS" = "1" ]; then
  sudo -u postgres psql -c "ALTER DATABASE ${PG_DB} OWNER TO ${PG_USER};" >/dev/null 2>&1
  vader_success "Database '${PG_DB}' already exists (ownership verified)."
else
  if sudo -u postgres psql -c "CREATE DATABASE ${PG_DB} OWNER ${PG_USER};" >/dev/null 2>&1; then
    vader_success "Database '${PG_DB}' created."
  else
    vader_error "Failed to create database '${PG_DB}'."
    exit 1
  fi
fi

ensure_pg_password_auth
ensure_vector_extension "$PG_PASS" || true

# ─── Step 7: Write DATABASE_URL to .env ───────────────────────────────────────

DATABASE_URL="postgresql://${PG_USER}:${PG_PASS}@${PG_HOST}:${PG_PORT}/${PG_DB}"

vader_info "Writing DATABASE_URL to .env..."
if [ -f "$ENV_FILE" ]; then
  grep -v '^DATABASE_URL=' "$ENV_FILE" > "${ENV_FILE}.tmp" && mv "${ENV_FILE}.tmp" "$ENV_FILE"
fi

echo "DATABASE_URL=${DATABASE_URL}" >> "$ENV_FILE"
vader_success "DATABASE_URL written to .env."

# ─── Step 8: Verify connection ────────────────────────────────────────────────

vader_info "Verifying PostgreSQL connection..."
if PGPASSWORD="$PG_PASS" psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -c "SELECT 1;" >/dev/null 2>&1; then
  vader_success "PostgreSQL connection verified. Database is ready."

  # ─── Step 9: Re-sync the Claude Code 'postgres' MCP server (best-effort) ─────
  # The MCP server config caches the DB password in its connection string. When
  # we rotate the password above (Step 4), that cached copy goes stale and shows
  # up as "postgres: failed — Connection closed" in /doctor. Re-point it at the
  # freshly-written DATABASE_URL. Guarded so it's a no-op on machines without the
  # claude CLI or without a 'postgres' MCP server already registered.
  if command -v claude >/dev/null 2>&1 && (cd "$SCRIPT_DIR" && claude mcp get postgres >/dev/null 2>&1); then
    vader_info "Re-syncing Claude Code 'postgres' MCP server with new credentials..."
    if (cd "$SCRIPT_DIR" \
          && claude mcp remove postgres >/dev/null 2>&1 \
          && claude mcp add postgres -- npx -y @ahmetkca/mcp-server-postgres "$DATABASE_URL" >/dev/null 2>&1); then
      vader_success "Claude Code 'postgres' MCP server updated."
    else
      vader_warn "Could not auto-update the 'postgres' MCP server; run /doctor in Claude Code if it reports a failure."
    fi
  fi

  exit 0
else
  vader_error "PostgreSQL connection verification failed."
  vader_warn "Check pg_hba.conf allows md5/scram-sha-256 auth for local connections."
  diagnose_postgres_error "connection failed"
  exit 1
fi
