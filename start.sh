#!/usr/bin/env bash
# Start, stop and build lingua-records locally: the API, the live Commons sync and,
# optionally, the lingua-deck front end.
#
#   ./start.sh                 start the API and the live sync (skips what already runs)
#   ./start.sh --deck          the same, plus lingua-deck
#   ./start.sh status          what runs, and the live sync's position
#   ./start.sh stop [NAME…]    stop everything, or only api, live, deck
#   ./start.sh build [ARGS…]   build the database: migrate, languages, backfill, import.
#                              ARGS go to the backfill (default --all). Takes hours for --all.
#   ./start.sh build --languages ppl,oci   a few languages only
#
# Processes run in the background, detached from the terminal (they survive closing it).
# PIDs in tmp/*.pid, logs in tmp/: api.log, live-DATE.out (output), live-DATE.log (one line
# per change), deck.log. Settings: API_PORT (8000), DECK_PORT (8079), LINGUA_DECK (the
# lingua-deck folder, default ../../lingua-deck).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
TMP="$ROOT/tmp"
PY="$ROOT/.venv/bin/python"
API_PORT="${API_PORT:-8000}"
DECK_PORT="${DECK_PORT:-8079}"
DECK_DIR="$(cd "${LINGUA_DECK:-$ROOT/../../lingua-deck}" 2>/dev/null && pwd || true)"
NAMES=(api live deck)
mkdir -p "$TMP"

die() { echo "start.sh: $*" >&2; exit 1; }

# Node comes from nvm when it is not on the PATH (live sync and backfill need it)
need_node() {
  command -v node >/dev/null && return
  # shellcheck disable=SC1091
  [ -s "$HOME/.nvm/nvm.sh" ] && source "$HOME/.nvm/nvm.sh" >/dev/null
  command -v node >/dev/null || die "node not found (install Node.js 18+ or nvm)"
}
need_setup() {
  [ -x "$PY" ] || die "no .venv: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  [ -f config.ini ] || die "no config.ini: cp config.ini.sample config.ini, then fill in the database settings"
}

# --- processes ---------------------------------------------------------------------

# Command line of each process (from its start, not a shell that mentions it), to find one
# started outside this script
pattern() {
  case "$1" in
    api) echo "^[^ ]*python[^ ]* (-u )?manage.py runserver" ;;
    live) echo "^[^ ]*python[^ ]* (-u )?manage.py live_sync" ;;
    deck) echo "^[^ ]*node ${DECK_DIR:-lingua-deck}/node_modules/.bin/vite" ;;
  esac
}

# PID of a running process: from its PID file, else found by its command line
pid_of() {
  local file="$TMP/$1.pid" pid
  if [ -f "$file" ]; then
    pid="$(cat "$file")"
    if kill -0 "$pid" 2>/dev/null; then echo "$pid"; return; fi
    rm -f "$file"
  fi
  pid="$(pgrep -of "$(pattern "$1")" || true)" # the oldest: runserver's reloader, not its child
  [ -n "$pid" ] && echo "$pid"
  return 0
}

# Run a command detached, in its own process group (so stop ends its children too)
launch() {
  local name="$1" out="$2"
  shift 2
  setsid nohup "$@" >>"$out" 2>&1 </dev/null &
  echo $! >"$TMP/$name.pid"
}

start_api() {
  launch api "$TMP/api.log" "$PY" -u manage.py runserver "127.0.0.1:$API_PORT"
}
start_live() {
  need_node
  local day
  day="$(date -u +%F)"
  launch live "$TMP/live-$day.out" "$PY" -u manage.py live_sync --node "$(command -v node)" --log "$TMP/live-$day.log"
}
start_deck() {
  [ -n "$DECK_DIR" ] || die "lingua-deck not found: set LINGUA_DECK to its folder"
  [ -d "$DECK_DIR/node_modules" ] || die "lingua-deck has no node_modules: cd $DECK_DIR && npm ci"
  need_node
  (cd "$DECK_DIR" && export VITE_RECORDS_API="http://127.0.0.1:$API_PORT" && launch deck "$TMP/deck.log" npx vite --port "$DECK_PORT" --strictPort)
}

url_of() {
  case "$1" in
    api) echo "http://127.0.0.1:$API_PORT/api/v1/docs/" ;;
    live) echo "position: ./start.sh status" ;;
    deck) echo "http://localhost:$DECK_PORT/records/activity" ;;
  esac
}

# Records in the database, or "?" when it can't tell (no database, no tables)
records_count() {
  "$PY" manage.py shell -c "from records.models import Record; print(Record.objects.count())" 2>/dev/null | tail -n 1 || echo "?"
}

cmd_start() {
  local wanted=(api live) arg
  for arg in "$@"; do
    case "$arg" in
      --deck) wanted+=(deck) ;;
      *) die "unknown option: $arg (see the top of start.sh)" ;;
    esac
  done
  need_setup
  local count
  count="$(records_count)"
  case "$count" in
    "?") echo "Database not reachable or not migrated: check config.ini, then ./start.sh build" ;;
    0) echo "Database empty: ./start.sh build to load the recordings (the live sync only adds new ones)" ;;
  esac

  local name pid
  for name in "${wanted[@]}"; do
    pid="$(pid_of "$name")"
    if [ -n "$pid" ]; then
      echo "$name: already running (pid $pid)"
      continue
    fi
    "start_$name"
    sleep 1
    pid="$(pid_of "$name")"
    [ -n "$pid" ] || die "$name stopped at once: see the end of its log in tmp/"
    echo "$name: started (pid $pid) $(url_of "$name")"
  done
}

cmd_stop() {
  local names=("$@") name pid pgid
  [ ${#names[@]} -gt 0 ] || names=("${NAMES[@]}")
  for name in "${names[@]}"; do
    [[ " ${NAMES[*]} " == *" $name "* ]] || die "unknown name: $name (api, live or deck)"
    pid="$(pid_of "$name")"
    if [ -z "$pid" ]; then
      echo "$name: not running"
      continue
    fi
    pgid="$(ps -o pgid= -p "$pid" | tr -d ' ')"
    # Own process group (started here): stop the group, children included. Else the process
    # and its children (one started in a terminal shares that terminal's group).
    if [ "$pgid" = "$pid" ]; then kill -TERM -- "-$pgid" 2>/dev/null || true
    else pkill -TERM -P "$pid" 2>/dev/null || true; kill -TERM "$pid" 2>/dev/null || true
    fi
    for _ in {1..20}; do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
    rm -f "$TMP/$name.pid"
    if kill -0 "$pid" 2>/dev/null; then echo "$name: still running after 5 s (pid $pid)"; else echo "$name: stopped"; fi
  done
}

cmd_status() {
  local name pid
  for name in "${NAMES[@]}"; do
    pid="$(pid_of "$name")"
    if [ -n "$pid" ]; then
      printf '%-5s running  pid %-7s up %s\n' "$name" "$pid" "$(ps -o etime= -p "$pid" | tr -d ' ')"
    else
      printf '%-5s stopped\n' "$name"
    fi
  done
  local status
  if status="$(curl -sf -H 'Accept: application/json' "http://127.0.0.1:$API_PORT/api/v1/status" 2>/dev/null)"; then
    echo "$status" | "$PY" -c '
import json, sys
s = json.load(sys.stdin)["query"]["status"]
lag = s.get("live_lag_seconds")
lag = "?" if lag is None else f"{lag / 3600:.1f} h" if lag >= 3600 else f"{lag / 60:.0f} min" if lag >= 60 else f"{lag:.0f} s"
position, counts = s.get("last_live_event_at"), s.get("live_counts")
print(f"live position: {position} (behind: {lag}), changes: {counts}")
'
  else
    echo "API not answering on port $API_PORT"
  fi
}

cmd_build() {
  need_setup
  need_node
  [ -d node_modules ] || npm ci
  local args=("$@") output="$TMP/backfill.ndjson"
  [ ${#args[@]} -gt 0 ] || args=(--all)
  echo "1/4 Database tables"
  "$PY" manage.py migrate
  echo "2/4 Languages"
  "$PY" manage.py import_dump --type languages
  echo "3/4 Recordings from Commons into $output (after a failure: ./start.sh build ${args[*]} --resume)"
  node sync/backfill.mjs "${args[@]}" --output "$output"
  echo "4/4 Import"
  "$PY" manage.py import_dump --type files --file "$output"
  echo "Done: $(records_count) records. Next: ./start.sh"
}

case "${1:-start}" in
  start) shift || true; cmd_start "$@" ;;
  --deck) cmd_start "$@" ;;
  stop) shift; cmd_stop "$@" ;;
  status) cmd_status ;;
  build) shift; cmd_build "$@" ;;
  -h | --help | help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) die "unknown command: $1 (start, stop, status, build)" ;;
esac
