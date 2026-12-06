#!/usr/bin/env bash
# llm container entrypoint (DOC3-private_deployment §P.3.11; PD-14 at start, RT-02, RT-05).
#
# 1. probe.sh --once: a default route (or an unreadable route table) refuses the start, because
#    llama-server listens on 0.0.0.0 and that is only acceptable on the internal `core` network.
# 2. sha256 of /models/$MODEL_FILE against MODEL_SHA256; /run/probes/llm.json gets the weights
#    block {file, size, mtime, sha256, match} (probe schema v1). The probe loop re-stats the file
#    every round and reports match=false once its size or mtime moves away from the hashed state.
# 3. exec llama-server with the §P.3.11 flags only on a match; the probe loop runs beside it.
# Extra arguments are allow-listed: only --no-cache-prompt (canary-gate runs) reaches
# llama-server; anything else is refused, so the model, listener, KV cache type and download
# options stay as fixed here (never -hf, --slot-save-path or a q4_0 KV cache: E15, E19, E22).
#
# Exit codes: 2 configuration, 3 default route present, 4 weights file missing, 5 sha256
# mismatch, 6 argument not allowed.
set -o pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PROBE="$HERE/probe.sh"
MODELS_DIR="${MODELS_DIR:-/models}"

die() {
  local code="$1"
  shift
  echo "llm-entrypoint: $*" >&2
  exit "$code"
}

for arg in "$@"; do
  case "$arg" in
    --no-cache-prompt) ;;
    *) die 6 "argument not allowed: $arg (allowed: --no-cache-prompt)" ;;
  esac
done

export PROBE_SERVICE=llm
export PROBE_REQUIRED_ENV="MODEL_FILE MODEL_SHA256 CTX_TOKENS"
export PROBE_GPU=1   # RT-08: the gpu list from nvidia-smi

probe_or_refuse() {
  "$PROBE" --once
  local rc=$?
  case "$rc" in
    0|1) ;;
    10) die 3 "default route present (probe.sh); refusing to start llama-server on 0.0.0.0" ;;
    *) die 2 "probe.sh failed (exit $rc)" ;;
  esac
}

probe_or_refuse

MODEL_FILE="${MODEL_FILE:-}"
[[ "$MODEL_FILE" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die 2 "MODEL_FILE must be a plain file name under $MODELS_DIR"
expected="$(printf '%s' "${MODEL_SHA256:-}" | tr '[:upper:]' '[:lower:]')"
expected="${expected#sha256:}"
[[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die 2 "MODEL_SHA256 must be 64 hex characters (an optional sha256: prefix is allowed)"
[[ "${CTX_TOKENS:-}" =~ ^[1-9][0-9]*$ ]] || die 2 "CTX_TOKENS must be a positive integer"

weights="$MODELS_DIR/$MODEL_FILE"
[ -f "$weights" ] || die 4 "weights file $weights not found"

if stat -c %s "$weights" >/dev/null 2>&1; then
  size="$(stat -c %s "$weights")"
  mtime="$(stat -c %Y "$weights")"
else
  size="$(stat -f %z "$weights")"
  mtime="$(stat -f %m "$weights")"
fi
if command -v sha256sum >/dev/null 2>&1; then
  actual="$(sha256sum "$weights" | cut -d' ' -f1)"
else
  actual="$(shasum -a 256 "$weights" | cut -d' ' -f1)"
fi
[[ "$actual" =~ ^[0-9a-f]{64}$ ]] || die 4 "could not hash $weights"

export PROBE_WEIGHTS_FILE="$weights" PROBE_WEIGHTS_SHA256="$actual" \
  PROBE_WEIGHTS_SIZE="$size" PROBE_WEIGHTS_MTIME="$mtime"
if [ "$actual" = "$expected" ]; then export PROBE_WEIGHTS_MATCH=1; else export PROBE_WEIGHTS_MATCH=0; fi

probe_or_refuse

[ "$PROBE_WEIGHTS_MATCH" = 1 ] || die 5 "sha256 mismatch for $MODEL_FILE: expected $expected, got $actual"

"$PROBE" --watch-pid $$ &

exec llama-server --host 0.0.0.0 --port 8080 -m "$weights" -c "$CTX_TOKENS" -ngl all --parallel 1 \
  -ctk q8_0 -ctv q8_0 --jinja --metrics --offline --reasoning-format auto --no-ui "$@"
