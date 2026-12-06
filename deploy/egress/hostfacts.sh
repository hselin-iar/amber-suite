#!/usr/bin/env bash
# Host facts for the posture checks (DOC3-private_deployment §P.3.10; read by
# src/amber/deployment/posture/hostfacts.py, RT-07 and RT-10). Writes, under ${AMBER_HOME}/hostfacts:
#   compose_ps.json  {ts, services: [one `docker compose ps --format json` object per service]}
#   runtime.json     {ts, runtime}: docker_linux_nvidia_ctk (Linux Docker Engine) or
#                    docker_desktop_wsl2 (Docker Desktop inside WSL2). On any other host (macOS
#                    Docker Desktop, Docker Desktop on plain Linux) no Runtime value fits, so the
#                    file is removed and RT-10 reads it as missing (fails closed).
#   edge_rule.json   through `edge_rule.sh status` (Linux only).
# Facts only; api's posture code decides. A fact that cannot be read is not written (an old file
# goes stale and fails closed).
#
# Usage: hostfacts.sh [--once | --loop]
#   --once (default)  one round; exit 0 when every file for this host was written, else 1
#   --loop            a round every HOSTFACTS_INTERVAL_S (default 30) seconds; writes its pid to
#                     ${AMBER_HOME}/hostfacts/refresher.pid; stops on SIGTERM
# Exit 2: usage or settings.
set -o pipefail
SCRIPT_NAME=hostfacts.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=../host/lib.sh
. "$HERE/../host/lib.sh"

MODE=once
case "${1:-}" in
  ""|--once) ;;
  --loop) MODE=loop ;;
  *) die 2 "usage: hostfacts.sh [--once | --loop]" ;;
esac
[ $# -le 1 ] || die 2 "usage: hostfacts.sh [--once | --loop]"
INTERVAL="${HOSTFACTS_INTERVAL_S:-30}"
[[ "$INTERVAL" =~ ^[1-9][0-9]*$ ]] || die 2 "HOSTFACTS_INTERVAL_S must be a positive integer"

HOME_DIR="$(amber_home)" || exit $?
DIR="$HOME_DIR/hostfacts"
mkdir -p "$DIR" || die 2 "cannot create $DIR"

# Prints the Runtime value of this host, nothing when none fits.
detect_runtime() {
  local os
  [ "$(host_os)" = Linux ] || return 0
  os="$(docker info --format '{{.OperatingSystem}}' 2>/dev/null)" || return 0
  [ -n "$os" ] || return 0
  case "$os" in
    *"Docker Desktop"*)
      if grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null; then
        echo docker_desktop_wsl2
      fi
      ;;
    *) echo docker_linux_nvidia_ctk ;;
  esac
}

write_runtime() {
  local runtime
  runtime="$(detect_runtime)"
  if [ -z "$runtime" ]; then
    rm -f "$DIR/runtime.json"
    return 0
  fi
  printf '{"ts": "%s", "runtime": "%s"}\n' "$(utc_now)" "$runtime" | write_atomic "$DIR/runtime.json"
}

# `docker compose ps --format json` prints a JSON array (older Compose) or one object per line
# (Compose >= 2.21); both become the `services` array.
write_compose_ps() {
  local out services
  out="$(compose ps --format json 2>/dev/null)" || return 1
  case "$out" in
    "") services="[]" ;;
    \[*) services="$out" ;;
    \{*) services="[$(printf '%s\n' "$out" | grep -v '^[[:space:]]*$' | paste -sd, -)]" ;;
    *) return 1 ;;
  esac
  printf '{"ts": "%s", "services": %s}\n' "$(utc_now)" "$services" | write_atomic "$DIR/compose_ps.json"
}

round() {
  local rc=0
  write_runtime || { echo "hostfacts.sh: runtime.json not written" >&2; rc=1; }
  write_compose_ps || { echo "hostfacts.sh: compose_ps.json not written" >&2; rc=1; }
  if [ "$(host_os)" = Linux ]; then
    "$HERE/edge_rule.sh" status || { echo "hostfacts.sh: edge_rule.json not written" >&2; rc=1; }
  fi
  return "$rc"
}

if [ "$MODE" = once ]; then
  round
  exit $?
fi

echo "$$" | write_atomic "$DIR/refresher.pid" || die 2 "cannot write $DIR/refresher.pid"
trap 'exit 0' TERM INT
while :; do
  round
  sleep "$INTERVAL" &
  wait $!
done
