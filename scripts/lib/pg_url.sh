#!/usr/bin/env bash
# Parse a PostgreSQL URL without touching a database.
#
#   pg_url_parse "postgresql://user:pass@host:5432/db?sslmode=require"
#   -> PG_URL_USER=user PG_URL_PASS=pass PG_URL_HOST=host PG_URL_PORT=5432 PG_URL_DB=db
#
# Returns 1 (and clears the variables) when the string is not a postgresql://
# URL or names no user or database. Password, host and port may be empty. A
# ?host= or ?port= option wins over the address, as it does in the backend
# (?host=/run/postgresql names a socket folder). Values are returned as written:
# '@', '/' and other special characters are percent-encoded in a URL, and
# pg_url_decode gives the plain text.
pg_url_decode() {
  local s="$1" out="" char
  while [ "${s#*%}" != "$s" ]; do
    out+="${s%%\%*}"
    s="${s#*%}"
    case "$s" in
      [0-9A-Fa-f][0-9A-Fa-f]*) printf -v char '%b' "\\x${s:0:2}"; out+="$char"; s="${s:2}" ;;
      *) out+="%" ;;  # not an escape: kept as written, as the backend does
    esac
  done
  printf '%s' "$out$s"
}

pg_url_parse() {
  local url="$1"
  PG_URL_USER=""; PG_URL_PASS=""; PG_URL_HOST=""; PG_URL_PORT=""; PG_URL_DB=""
  case "$url" in
    postgresql://*|postgres://*|postgresql+*://*) ;;
    *) return 1 ;;
  esac
  local rest="${url#*://}"
  local auth="" hostpart="$rest"
  if [ "${rest#*@}" != "$rest" ]; then
    auth="${rest%%@*}"
    hostpart="${rest#*@}"
  fi
  if [ -n "$auth" ]; then
    PG_URL_USER="${auth%%:*}"
    [ "${auth#*:}" != "$auth" ] && PG_URL_PASS="${auth#*:}"
  fi
  local hp="${hostpart%%/*}" db=""
  [ "${hostpart#*/}" != "$hostpart" ] && db="${hostpart#*/}"
  local query="" option
  [ "${db#*\?}" != "$db" ] && query="${db#*\?}"
  db="${db%%\?*}"
  PG_URL_HOST="${hp%%:*}"
  [ "${hp#*:}" != "$hp" ] && PG_URL_PORT="${hp#*:}"
  PG_URL_DB="$db"
  while [ -n "$query" ]; do
    option="${query%%&*}"
    case "$option" in
      host=?*) PG_URL_HOST="${option#host=}" ;;
      port=?*) PG_URL_PORT="${option#port=}" ;;
    esac
    [ "${query#*&}" != "$query" ] || break
    query="${query#*&}"
  done
  [ -n "$PG_URL_USER" ] && [ -n "$PG_URL_DB" ]
}
