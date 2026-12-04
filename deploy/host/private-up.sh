#!/usr/bin/env bash
# make private-up (DOC3-private_deployment §P.3.10).
# Linux: edge_rule.sh install (root), compose up --wait, host facts once, the host-facts refresher
#        (root, pid in ${AMBER_HOME}/hostfacts/refresher.pid), `amber.deployment.cli check` in api.
# macOS: DEV MODE, NOT A PROOF (deploy/private.macos.yml): no host rule; the GGUF hash is checked
#        by fetch_weights.py verify, llama-server starts natively on 127.0.0.1:8080 (Metal; pid in
#        ${AMBER_HOME}/run/llama-server.pid), then the same compose up, facts, refresher and check.
# The check decides; this script only reports its exit code.
# Exit: 0 check passed (console URL printed), 1 blocking finding, 2 check could not run or a
#       setting is missing, 3 the stack or a host step failed to start, 4 unsupported host OS.
set -o pipefail
SCRIPT_NAME=private-up.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

OS="$(host_os)"
case "$OS" in
  Linux|Darwin) ;;
  *) die 4 "unsupported host '$OS' (Windows: deploy/host/private-up.ps1)" ;;
esac

HOME_DIR="$(amber_home)" || exit $?
SUDO="$(sudo_prefix)"
mkdir -p "$HOME_DIR/hostfacts" "$HOME_DIR/requests" || die 3 "cannot create directories under AMBER_HOME"

start_native_llm() {
  local model sha ctx weights pidfile pid
  model="$(need_key MODEL_FILE)" || exit $?
  sha="$(need_key MODEL_SHA256)" || exit $?
  ctx="$(need_key CTX_TOKENS)" || exit $?
  [[ "$model" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die 2 "MODEL_FILE must be a plain file name"
  [[ "$ctx" =~ ^[1-9][0-9]*$ ]] || die 2 "CTX_TOKENS must be a positive integer"
  weights="$HOME_DIR/weights/$model"
  mkdir -p "$HOME_DIR/run" "$HOME_DIR/logs" || die 3 "cannot create run/ and logs/ under AMBER_HOME"
  pidfile="$HOME_DIR/run/llama-server.pid"
  pid="$(cat "$pidfile" 2>/dev/null)"
  if [[ "$pid" =~ ^[1-9][0-9]*$ ]] && kill -0 "$pid" 2>/dev/null; then
    echo "private-up: native llama-server already running (pid $pid)"
    return 0
  fi
  "${AMBER_PYTHON:-python3}" "$AMBER_DEPLOY/weights/fetch_weights.py" verify --file "$weights" --sha256 "$sha"
  case $? in
    0) ;;
    1) die 3 "weights hash does not match MODEL_SHA256; llama-server not started" ;;
    *) die 2 "could not verify $weights" ;;
  esac
  command -v llama-server >/dev/null 2>&1 || die 3 "llama-server not on PATH (brew install llama.cpp, Metal build)"
  nohup llama-server --host 127.0.0.1 --port 8080 -m "$weights" -c "$ctx" -ngl all --parallel 1 \
    -ctk q8_0 -ctv q8_0 --jinja --metrics --offline --reasoning-format auto --no-ui \
    >> "$HOME_DIR/logs/llama-server.log" 2>&1 &
  echo "$!" | write_atomic "$pidfile" || die 3 "cannot write $pidfile"
  echo "private-up: native llama-server started (pid $!, log $HOME_DIR/logs/llama-server.log)"
}

start_refresher() {
  local pid
  pid="$(cat "$HOME_DIR/hostfacts/refresher.pid" 2>/dev/null)"
  if [[ "$pid" =~ ^[1-9][0-9]*$ ]] && kill -0 "$pid" 2>/dev/null; then
    return 0
  fi
  # shellcheck disable=SC2086  # $SUDO is empty or one word
  nohup $SUDO env AMBER_ENV_FILE="$ENV_FILE" AMBER_HOME="$HOME_DIR" AMBER_FW_BACKEND="${AMBER_FW_BACKEND:-}" "$AMBER_DEPLOY/egress/hostfacts.sh" --loop \
    >> "$HOME_DIR/hostfacts/refresher.log" 2>&1 &
}

if [ "$OS" = Darwin ]; then
  dev_mode_banner
  start_native_llm
else
  # shellcheck disable=SC2086
  $SUDO env AMBER_ENV_FILE="$ENV_FILE" AMBER_HOME="$HOME_DIR" AMBER_FW_BACKEND="${AMBER_FW_BACKEND:-}" "$AMBER_DEPLOY/egress/edge_rule.sh" install \
    || die 3 "edge_rule.sh install failed; stack not started"
fi

compose up -d --wait || die 3 "docker compose up failed"
# shellcheck disable=SC2086
$SUDO env AMBER_ENV_FILE="$ENV_FILE" AMBER_HOME="$HOME_DIR" AMBER_FW_BACKEND="${AMBER_FW_BACKEND:-}" "$AMBER_DEPLOY/egress/hostfacts.sh" --once \
  || echo "private-up: some host facts were not written; the check fails closed on them" >&2
start_refresher

amber_cli check
rc=$?
[ "$OS" = Darwin ] && dev_mode_banner
case "$rc" in
  0) echo "private-up: check passed. Console: $CONSOLE_URL"; exit 0 ;;
  1) echo "private-up: check found a blocking finding; runs are refused until it is fixed" >&2; exit 1 ;;
  *) echo "private-up: check could not run (exit $rc)" >&2; exit 2 ;;
esac
