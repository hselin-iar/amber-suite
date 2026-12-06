#!/usr/bin/env bash
# Container self-probe (DOC3-private_deployment §P.3.5 RT-02/RT-03/RT-04) for llm and checker.
#
# Writes <PROBE_OUT_DIR>/<PROBE_SERVICE>.json (probe schema v1) atomically:
#   {"schema": 1, "service", "ts", "default_route", "egress_unreachable", "dns_blocked",
#    "env_present": {NAME: bool}, "ok"} plus "weights" {file, size, mtime, sha256, match} when
#    llm-entrypoint.sh passes the start-time facts of the weights file, and "gpu" (RT-08) when
#    PROBE_GPU=1: one {name, memory_total_mb, driver_version} per device from nvidia-smi; [] when
#    nvidia-smi is absent or fails; the key is left out when its output cannot be parsed.
# default_route covers IPv4 (PROBE_ROUTE_FILE) and IPv6: the ipv6_route table beside it
# (PROBE_ROUTE6_FILE, default <dir of PROBE_ROUTE_FILE>/ipv6_route). A default row there is ::/0
# without the reject flag; an absent IPv6 table means the kernel has no IPv6 (no route).
# The script records facts only; api's posture code decides what they mean (deploy/ holds no
# policy). Anything it cannot establish is recorded as the unsafe answer (fail closed).
#
# Usage: probe.sh [--once] [--watch-pid PID]
#   --once           probe once; exit 0 ok, 10 default route present (or route table unreadable),
#                    1 another fact is not ok, 2 usage/config error, 3 the probe file was not written
#   --watch-pid PID  loop mode only: stop once PID is gone (the server this probe sits beside)
# Environment:
#   PROBE_SERVICE        service name, [a-z][a-z0-9_-]* (required)
#   PROBE_OUT_DIR        default /run/probes
#   PROBE_ROUTE_FILE     default /proc/net/route
#   PROBE_ROUTE6_FILE    default: ipv6_route in the directory of PROBE_ROUTE_FILE
#   PROBE_GPU            1: add the gpu list (llm-entrypoint.sh sets it)
#   PROBE_GPU_CMD        command printing `nvidia-smi --query-gpu=name,memory.total,driver_version
#                        --format=csv,noheader,nounits` rows; default: nvidia-smi with those flags
#   PROBE_INTERVAL_S     loop period, default 60
#   PROBE_REQUIRED_ENV   names (comma or space separated) whose presence is reported, never values
#   PROBE_CONNECT_CMD    command run as `<cmd> 192.0.2.1 443`; default: bash /dev/tcp, 3 s timeout
#   PROBE_DNS_CMD        command run as `<cmd> example.com`; default: getent ahosts, 3 s timeout
#   PROBE_WEIGHTS_FILE   weights path hashed at start (set by llm-entrypoint.sh, with the next four)
#   PROBE_WEIGHTS_SHA256 its sha256 at start (64 hex); never recomputed here (multi-GB file)
#   PROBE_WEIGHTS_SIZE, PROBE_WEIGHTS_MTIME   its size and mtime at start
#   PROBE_WEIGHTS_MATCH  1 when that sha256 matched MODEL_SHA256
# Each round re-stats the file and writes its current size and mtime; match (and ok) turn false
# when the start hash did not match, or the file is gone, or its size or mtime changed since start.
set -o pipefail

DOC_IP=192.0.2.1   # TEST-NET-1 (RFC 5737): never routed
DOC_PORT=443
DNS_NAME=example.com

usage() {
  echo "usage: probe.sh [--once] [--watch-pid PID]" >&2
  exit 2
}

ONCE=0
WATCH_PID=""
while [ $# -gt 0 ]; do
  case "$1" in
    --once) ONCE=1 ;;
    --watch-pid)
      [ $# -ge 2 ] || usage
      WATCH_PID="$2"
      shift
      ;;
    *) usage ;;
  esac
  shift
done

SERVICE="${PROBE_SERVICE:-}"
OUT_DIR="${PROBE_OUT_DIR:-/run/probes}"
ROUTE_FILE="${PROBE_ROUTE_FILE:-/proc/net/route}"
ROUTE6_FILE="${PROBE_ROUTE6_FILE:-$(dirname "$ROUTE_FILE")/ipv6_route}"
INTERVAL="${PROBE_INTERVAL_S:-60}"

[[ "$SERVICE" =~ ^[a-z][a-z0-9_-]*$ ]] || { echo "probe.sh: PROBE_SERVICE must match [a-z][a-z0-9_-]*" >&2; exit 2; }
[[ "$INTERVAL" =~ ^[1-9][0-9]*$ ]] || { echo "probe.sh: PROBE_INTERVAL_S must be a positive integer" >&2; exit 2; }
[ -z "$WATCH_PID" ] || [[ "$WATCH_PID" =~ ^[1-9][0-9]*$ ]] || { echo "probe.sh: --watch-pid takes a pid" >&2; exit 2; }

REQUIRED_ENV="$(printf '%s' "${PROBE_REQUIRED_ENV:-}" | tr ',' ' ')"
for name in $REQUIRED_ENV; do
  [[ "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || { echo "probe.sh: bad name in PROBE_REQUIRED_ENV: $name" >&2; exit 2; }
done

WEIGHTS_FILE="${PROBE_WEIGHTS_FILE:-}"
if [ -n "$WEIGHTS_FILE" ]; then
  [[ "$(basename "$WEIGHTS_FILE")" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "probe.sh: PROBE_WEIGHTS_FILE must end in a plain file name" >&2; exit 2; }
  [[ "${PROBE_WEIGHTS_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] || { echo "probe.sh: PROBE_WEIGHTS_SHA256 must be 64 lowercase hex" >&2; exit 2; }
  [[ "${PROBE_WEIGHTS_SIZE:-}" =~ ^[0-9]+$ ]] || { echo "probe.sh: PROBE_WEIGHTS_SIZE must be an integer" >&2; exit 2; }
  [[ "${PROBE_WEIGHTS_MTIME:-}" =~ ^[0-9]+$ ]] || { echo "probe.sh: PROBE_WEIGHTS_MTIME must be an integer" >&2; exit 2; }
fi

# Prints "<size> <mtime>" of a file (GNU stat, else BSD stat), nothing when it is gone.
file_facts() {
  if stat -c '%s %Y' "$1" 2>/dev/null; then
    return
  fi
  stat -f '%z %m' "$1" 2>/dev/null
}

with_timeout() {
  if command -v timeout >/dev/null 2>&1; then
    timeout 3 "$@"
  else
    "$@"
  fi
}

default_connect() {
  with_timeout bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$1" "$2"
}

default_dns() {
  command -v getent >/dev/null 2>&1 || { echo "getent missing" >&2; return 0; }   # unknown: not blocked
  with_timeout getent ahosts "$1" >/dev/null
}

# Prints true when /proc/net/route has a destination 00000000 row, or when the table cannot be
# read or parsed (empty file, wrong header, short row, non-hex destination); false otherwise.
default_route() {
  [ -r "$ROUTE_FILE" ] || { echo true; return; }
  local header=1 found=false iface dest gw rest
  while IFS=$' \t' read -r iface dest gw rest || [ -n "$iface" ]; do
    if [ "$header" = 1 ]; then
      [ "$iface" = Iface ] && [ "$dest" = Destination ] || { echo true; return; }
      header=0
      continue
    fi
    [ -n "$iface" ] || continue
    [ -n "$gw" ] || { echo true; return; }
    [[ "$dest" =~ ^[0-9A-Fa-f]{8}$ ]] || { echo true; return; }
    [ "$dest" = 00000000 ] && found=true
  done < "$ROUTE_FILE"
  [ "$header" = 0 ] || { echo true; return; }
  [ "$found" = true ] && { echo true; return; }
  default_route6
}

# Prints true when the IPv6 table has a ::/0 row without RTF_REJECT (0x0200), or cannot be read
# or parsed; false when it has none or the kernel has no IPv6 table at all.
default_route6() {
  [ -e "$ROUTE6_FILE" ] || { echo false; return; }
  [ -r "$ROUTE6_FILE" ] || { echo true; return; }
  local dest plen src splen gw metric refcnt use flags rest
  while read -r dest plen src splen gw metric refcnt use flags rest || [ -n "$dest" ]; do
    [ -n "$dest" ] || continue
    if ! [[ "$dest" =~ ^[0-9a-fA-F]{32}$ && "$plen" =~ ^[0-9a-fA-F]{2}$ && "$flags" =~ ^[0-9a-fA-F]{8}$ ]]; then
      echo true
      return
    fi
    if [ "$dest" = 00000000000000000000000000000000 ] && [ "$plen" = 00 ] \
        && [ $((16#$flags & 0x0200)) -eq 0 ]; then
      echo true
      return
    fi
  done < "$ROUTE6_FILE"
  echo false
}

# Prints the gpu JSON array, or nothing when the nvidia-smi output cannot be parsed.
gpu_json() {
  local out line name mem driver json="" sep=""
  if [ -n "${PROBE_GPU_CMD:-}" ]; then
    out="$("$PROBE_GPU_CMD" 2>/dev/null)" || { echo "[]"; return; }
  elif command -v nvidia-smi >/dev/null 2>&1; then
    out="$(with_timeout nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits 2>/dev/null)" \
      || { echo "[]"; return; }
  else
    echo "[]"
    return
  fi
  while IFS= read -r line || [ -n "$line" ]; do
    [ -n "$line" ] || continue
    [[ "$line" =~ ^[[:space:]]*([^,]*[^,[:space:]])[[:space:]]*,[[:space:]]*([0-9]+)[[:space:]]*,[[:space:]]*([0-9A-Za-z.]+)[[:space:]]*$ ]] || return 0
    name="$(printf '%s' "${BASH_REMATCH[1]}" | tr -c 'A-Za-z0-9 ._()/+-' '?')"
    mem="${BASH_REMATCH[2]}"
    driver="${BASH_REMATCH[3]}"
    json="$json$sep{\"name\": \"$name\", \"memory_total_mb\": $((10#$mem)), \"driver_version\": \"$driver\"}"
    sep=", "
  done <<GPU_ROWS
$out
GPU_ROWS
  echo "[$json]"
}

egress_unreachable() {
  local out rc
  if [ -n "${PROBE_CONNECT_CMD:-}" ]; then
    out="$("$PROBE_CONNECT_CMD" "$DOC_IP" "$DOC_PORT" 2>&1)"
  else
    out="$(default_connect "$DOC_IP" "$DOC_PORT" 2>&1)"
  fi
  rc=$?
  if [ "$rc" -ne 0 ] && printf '%s' "$out" | tr '[:upper:]' '[:lower:]' | grep -q "network is unreachable"; then
    echo true
  else
    echo false
  fi
}

dns_blocked() {
  if [ -n "${PROBE_DNS_CMD:-}" ]; then
    "$PROBE_DNS_CMD" "$DNS_NAME" >/dev/null 2>&1
  else
    default_dns "$DNS_NAME" >/dev/null 2>&1
  fi
  if [ $? -ne 0 ]; then echo true; else echo false; fi
}

# Writes the probe file; sets PROBE_RC (0 ok, 10 default route, 1 other, 3 not written).
probe_once() {
  local route egress dns ts env_json="" env_ok=true weights="" gpu="" ok name sep="" final tmp
  route="$(default_route)"
  egress="$(egress_unreachable)"
  dns="$(dns_blocked)"
  ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  for name in $REQUIRED_ENV; do
    if [ -n "${!name:-}" ]; then
      env_json="$env_json$sep\"$name\": true"
    else
      env_json="$env_json$sep\"$name\": false"
      env_ok=false
    fi
    sep=", "
  done
  ok=true
  [ "$route" = false ] && [ "$egress" = true ] && [ "$dns" = true ] && [ "$env_ok" = true ] || ok=false
  if [ -n "$WEIGHTS_FILE" ]; then
    local facts size=0 mtime=0 match=false
    facts="$(file_facts "$WEIGHTS_FILE")"
    if [ -f "$WEIGHTS_FILE" ] && [[ "$facts" =~ ^([0-9]+)\ ([0-9]+)$ ]]; then
      size="${BASH_REMATCH[1]}"
      mtime="${BASH_REMATCH[2]}"
      if [ "${PROBE_WEIGHTS_MATCH:-0}" = 1 ] && [ "$size" = "$PROBE_WEIGHTS_SIZE" ] \
          && [ "$mtime" = "$PROBE_WEIGHTS_MTIME" ]; then
        match=true
      fi
    fi
    weights=", \"weights\": {\"file\": \"$(basename "$WEIGHTS_FILE")\", \"size\": $size, \"mtime\": $mtime, \"sha256\": \"$PROBE_WEIGHTS_SHA256\", \"match\": $match}"
    [ "$match" = true ] || ok=false
  fi
  if [ "${PROBE_GPU:-0}" = 1 ]; then
    gpu="$(gpu_json)"
    [ -z "$gpu" ] || gpu=", \"gpu\": $gpu"
  fi
  final="$OUT_DIR/$SERVICE.json"
  tmp="$OUT_DIR/.$SERVICE.json.$$"
  if printf '{"schema": 1, "service": "%s", "ts": "%s", "default_route": %s, "egress_unreachable": %s, "dns_blocked": %s, "env_present": {%s}, "ok": %s%s%s}\n' \
      "$SERVICE" "$ts" "$route" "$egress" "$dns" "$env_json" "$ok" "$weights" "$gpu" > "$tmp" 2>/dev/null \
      && chmod 0644 "$tmp" && mv -f "$tmp" "$final"; then
    :
  else
    rm -f "$tmp" 2>/dev/null
    echo "probe.sh: cannot write $final" >&2
    PROBE_RC=3
    return
  fi
  if [ "$route" = true ]; then
    PROBE_RC=10
  elif [ "$ok" = true ]; then
    PROBE_RC=0
  else
    PROBE_RC=1
  fi
}

if [ "$ONCE" = 1 ]; then
  probe_once
  exit "$PROBE_RC"
fi

while :; do
  if [ -n "$WATCH_PID" ] && ! kill -0 "$WATCH_PID" 2>/dev/null; then
    exit 0
  fi
  probe_once
  sleep "$INTERVAL"
done
