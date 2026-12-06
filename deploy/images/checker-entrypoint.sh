#!/usr/bin/env bash
# checker container entrypoint (DOC3-private_deployment §P.3.11; PD-14 at start, RT-05).
#
# Recomputes the weights hash (weights_manifest.py: sha256 of the manifest of the baked
# snapshot dir) and compares it with /models/minicheck/WEIGHTS.sha256 written at build. The probe
# file /run/probes/checker.json gets the weights block {file, size, mtime, sha256, match}
# (probe schema v1) from the PROBE_WEIGHTS_* variables, exactly as llm-entrypoint.sh does, with
# the manifest file as the stat target. A mismatch (or an unreadable tree) reports match 0 and
# the service still starts: the verifier then fails closed. Then exec "$@" (the image CMD).
set -o pipefail

CACHE_DIR="${CHECKER_CACHE_DIR:-/models/minicheck}"
MANIFEST="$CACHE_DIR/WEIGHTS.manifest"
BAKED="$CACHE_DIR/WEIGHTS.sha256"
ZERO="$(printf '0%.0s' $(seq 1 64))"

snapshots=("$CACHE_DIR"/models--*/snapshots/*/)
actual="$ZERO"
expected=""
[ -f "$BAKED" ] && expected="$(tr -d '[:space:]' < "$BAKED")"
if [ "${#snapshots[@]}" -eq 1 ] && [ -d "${snapshots[0]}" ]; then
  out="$(python /app/weights_manifest.py "${snapshots[0]%/}")" || out=""
  [[ "$out" =~ ^[0-9a-f]{64}$ ]] && actual="$out"
else
  echo "checker-entrypoint: expected exactly one snapshot under $CACHE_DIR" >&2
fi

size=0
mtime=0
if [ -f "$MANIFEST" ]; then
  if stat -c %s "$MANIFEST" >/dev/null 2>&1; then
    size="$(stat -c %s "$MANIFEST")"
    mtime="$(stat -c %Y "$MANIFEST")"
  else
    size="$(stat -f %z "$MANIFEST")"
    mtime="$(stat -f %m "$MANIFEST")"
  fi
fi

export PROBE_WEIGHTS_FILE="$MANIFEST" PROBE_WEIGHTS_SHA256="$actual" \
  PROBE_WEIGHTS_SIZE="$size" PROBE_WEIGHTS_MTIME="$mtime"
if [ "$actual" != "$ZERO" ] && [ "$actual" = "$expected" ]; then
  export PROBE_WEIGHTS_MATCH=1
else
  export PROBE_WEIGHTS_MATCH=0
  echo "checker-entrypoint: weights hash mismatch: baked '${expected:-none}', got $actual" >&2
fi

exec "$@"
