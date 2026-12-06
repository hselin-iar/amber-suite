#!/usr/bin/env bash
# Linux host zero-egress capture helper (DOC3-private_deployment §P.3.12; bash 3.2+).
#
# Holds no policy: collects pre/post edge counter snapshots, runs tcpdump over non-local dsts for
# the caller-set duration, records the real capture window (capture_window.env: WINDOW_START,
# WINDOW_END, ISO UTC), the docker network CIDRs (compose_cidrs.txt; none is an error) and
# `journalctl -k` `PD_EDGE_DROP` lines for `amber-deploy proof`.
# Usage: capture_linux.sh [--dry-run] [--out-dir PATH] --duration SECONDS
set -o pipefail
SCRIPT_NAME=capture_linux.sh
# shellcheck source=../host/lib.sh
. "$(cd "$(dirname "$0")" && pwd)/../host/lib.sh"

DRY_RUN=0
DURATION=""
USAGE="usage: capture_linux.sh [--dry-run] [--out-dir PATH] --duration SECONDS"
OUT_DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --out-dir) OUT_DIR="${2:-}"; [ -n "$OUT_DIR" ] || die 2 "--out-dir requires a path"; shift 2 ;;
    --duration) DURATION="${2:-}"; [ -n "$DURATION" ] || die 2 "--duration requires seconds"; shift 2 ;;
    *) die 2 "$USAGE" ;;
  esac
done

case "$DURATION" in
  "") [ "$DRY_RUN" = 1 ] || die 2 "--duration SECONDS is required ($USAGE)" ;;
  *[!0-9]* | 0*) die 2 "--duration needs a positive whole number of seconds" ;;
esac

[ -n "$OUT_DIR" ] || OUT_DIR="$AMBER_REPO/reports/proof_capture"
BPF_FILTER='not (dst net 10.0.0.0/8 or dst net 172.16.0.0/12 or dst net 192.168.0.0/16 or dst net 127.0.0.0/8 or ip6 dst net ::1/128 or ip6 dst net fe80::/10)'

run() {
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ $*"
    return 0
  fi
  "$@"
}

if [ "$DRY_RUN" = 0 ] && [ "$(host_os)" != Linux ]; then
  die 4 "capture_linux.sh runs on Linux only (use --dry-run on $(host_os))"
fi

if [ "$DRY_RUN" = 0 ]; then
  mkdir -p "$OUT_DIR"
fi

SUDO_CMD="$(sudo_prefix)"
run ${SUDO_CMD:+$SUDO_CMD }"$AMBER_DEPLOY/egress/edge_rule.sh" status
if [ "$DRY_RUN" = 0 ] && [ -r "${AMBER_HOME:-/nonexistent}/hostfacts/edge_rule.json" ]; then
  cp "${AMBER_HOME}/hostfacts/edge_rule.json" "$OUT_DIR/edge_before.json"
fi

utc_now() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}
# The end stamp is taken after tcpdump stops and truncated to the second, so the recorded window
# never extends past the capture.
WINDOW_START="$(utc_now)"
run timeout "${DURATION:-SECONDS}" ${SUDO_CMD:+$SUDO_CMD }tcpdump -i any -nn -w "$OUT_DIR/run.pcap" "$BPF_FILTER" || true
WINDOW_END="$(utc_now)"
if [ "$DRY_RUN" = 0 ]; then
  printf 'WINDOW_START=%s\nWINDOW_END=%s\n' "$WINDOW_START" "$WINDOW_END" > "$OUT_DIR/capture_window.env"
fi

run ${SUDO_CMD:+$SUDO_CMD }"$AMBER_DEPLOY/egress/edge_rule.sh" status
if [ "$DRY_RUN" = 0 ] && [ -r "${AMBER_HOME:-/nonexistent}/hostfacts/edge_rule.json" ]; then
  cp "${AMBER_HOME}/hostfacts/edge_rule.json" "$OUT_DIR/edge_after.json"
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "+ docker network inspect ... > $OUT_DIR/compose_cidrs.txt"
  echo "+ journalctl -k --no-pager -g PD_EDGE_DROP > $OUT_DIR/journalctl_edge.log"
else
  NETWORKS="$(docker network ls -q)" || die 3 "docker network ls failed: no compose CIDR recorded"
  [ -n "$NETWORKS" ] || die 3 "docker lists no network: no compose CIDR recorded"
  # shellcheck disable=SC2086
  docker network inspect --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}' $NETWORKS > "$OUT_DIR/compose_cidrs.txt" \
    || die 3 "docker network inspect failed: no compose CIDR recorded"
  grep -q '[^[:space:]]' "$OUT_DIR/compose_cidrs.txt" || die 3 "docker network inspect gave no subnet: no compose CIDR recorded"
  journalctl -k --no-pager -g PD_EDGE_DROP > "$OUT_DIR/journalctl_edge.log" 2>/dev/null || true
fi
