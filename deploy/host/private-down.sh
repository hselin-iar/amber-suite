#!/usr/bin/env bash
# make private-down (DOC3-private_deployment §P.3.10): stop the stack, stop the host-facts
# refresher, remove the Linux host rule unless KEEP_RULE=1; on macOS also stop the native
# llama-server that private-up started (DEV MODE).
# Every step runs even when an earlier one fails. Exit 0 when all succeeded, else 1 (2: settings).
set -o pipefail
SCRIPT_NAME=private-down.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

OS="$(host_os)"
HOME_DIR="$(amber_home)" || exit $?
SUDO="$(sudo_prefix)"
rc=0

# stop_pidfile FILE PREFIX...: SIGTERM the pid in FILE (through PREFIX, e.g. sudo), then drop FILE.
stop_pidfile() {
  local file="$1" pid
  shift
  pid="$(cat "$file" 2>/dev/null)"
  [ -n "$pid" ] || return 0
  if [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then
    if "$@" kill -0 "$pid" 2>/dev/null; then
      "$@" kill "$pid" || return 1
    fi
  else
    echo "private-down: ignoring malformed pid file $file" >&2
  fi
  "$@" rm -f "$file"
}

[ "$OS" = Darwin ] && dev_mode_banner

compose down || { echo "private-down: docker compose down failed" >&2; rc=1; }

# shellcheck disable=SC2086  # $SUDO is empty or one word
stop_pidfile "$HOME_DIR/hostfacts/refresher.pid" $SUDO env || { echo "private-down: refresher not stopped" >&2; rc=1; }

if [ "$OS" = Darwin ]; then
  stop_pidfile "$HOME_DIR/run/llama-server.pid" env || { echo "private-down: llama-server not stopped" >&2; rc=1; }
elif [ "$OS" = Linux ]; then
  if [ "${KEEP_RULE:-0}" = 1 ]; then
    echo "private-down: KEEP_RULE=1, host DROP rule left in place"
  else
    # shellcheck disable=SC2086
    $SUDO env AMBER_ENV_FILE="$ENV_FILE" AMBER_HOME="$HOME_DIR" AMBER_FW_BACKEND="${AMBER_FW_BACKEND:-}" "$AMBER_DEPLOY/egress/edge_rule.sh" remove \
      || { echo "private-down: edge_rule.sh remove failed" >&2; rc=1; }
  fi
fi
exit "$rc"
