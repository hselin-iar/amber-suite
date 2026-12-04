#!/usr/bin/env bash
# Linux host DROP rule for the `edge` network (DOC3-private_deployment §P.3.10; RT-10).
#
# Usage: edge_rule.sh install|remove|status [--dry-run]
#   install  iptables: two DOCKER-USER rules (DROP, then LOG inserted above it), each added only
#            when `iptables -C` does not find it; nftables: prints the forward hooks of
#            `nft list ruleset`, checks deploy/egress/edge_drop.nft with `nft -c -f`, loads it.
#   remove   deletes those rules (iptables) or the `inet amber_edge` table (nftables).
#   status   writes ${AMBER_HOME}/hostfacts/edge_rule.json
#            {ts, backend, rule_present, subnet, drop_packets, log_packets, docker_version}.
#   --dry-run  prints every command that would change or read the firewall (prefixed "+ ") and
#            runs none of them; status writes nothing. Backend detection still runs the read-only
#            `iptables -S DOCKER-USER` unless AMBER_FW_BACKEND is set.
# Settings: AMBER_EDGE_SUBNET and AMBER_HOME (environment, else deploy/.env), AMBER_FW_BACKEND
# (iptables|nftables; default: iptables when `iptables -S DOCKER-USER` succeeds, else nftables).
# Needs root for real runs (make private-egress-rule runs it under sudo). Records facts only:
# RT-10 in api decides what they mean.
# Exit: 0 done, 1 a firewall command failed, 2 usage or settings, 3 status file not written,
#       4 not Linux.
set -o pipefail
SCRIPT_NAME=edge_rule.sh
# shellcheck source=../host/lib.sh
. "$(cd "$(dirname "$0")" && pwd)/../host/lib.sh"

usage() {
  die 2 "usage: edge_rule.sh install|remove|status [--dry-run]"
}

ACTION=""
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    install|remove|status) [ -z "$ACTION" ] || usage; ACTION="$arg" ;;
    --dry-run) DRY_RUN=1 ;;
    *) usage ;;
  esac
done
[ -n "$ACTION" ] || usage

if [ "$DRY_RUN" = 0 ] && [ "$(host_os)" != Linux ]; then
  die 4 "the host DROP rule is Linux only (Docker Desktop: RT-10 is skipped, see DOC3 §P.3.10)"
fi

SUBNET="$(need_key AMBER_EDGE_SUBNET)" || exit $?
valid_ipv4_cidr "$SUBNET" || die 2 "AMBER_EDGE_SUBNET is not an IPv4 CIDR: $SUBNET"
TEMPLATE="$AMBER_DEPLOY/egress/edge_drop.nft"
LOG_PREFIX="PD_EDGE_DROP "
MATCH=(-s "$SUBNET" -m conntrack ! --ctstate ESTABLISHED,RELATED)
DROP_RULE=("${MATCH[@]}" -j DROP)
LOG_RULE=("${MATCH[@]}" -m limit --limit 5/min -j LOG --log-prefix "$LOG_PREFIX")

# run CMD...: prints it under --dry-run, runs it otherwise.
run() {
  if [ "$DRY_RUN" = 1 ]; then
    local out="+" a
    for a in "$@"; do
      case "$a" in
        *[[:space:]!]*|"") out="$out '$a'" ;;
        *) out="$out $a" ;;
      esac
    done
    echo "$out"
    return 0
  fi
  "$@"
}

BACKEND="$(env_get AMBER_FW_BACKEND)"
case "$BACKEND" in
  iptables|nftables) ;;
  "")
    if iptables -S DOCKER-USER >/dev/null 2>&1; then BACKEND=iptables; else BACKEND=nftables; fi
    ;;
  *) die 2 "AMBER_FW_BACKEND must be iptables or nftables" ;;
esac

render_nft() {
  local out="$1"
  sed "s|@AMBER_EDGE_SUBNET@|$SUBNET|g" "$TEMPLATE" > "$out"
}

install_iptables() {
  if [ "$DRY_RUN" = 1 ] || ! iptables -C DOCKER-USER "${DROP_RULE[@]}" >/dev/null 2>&1; then
    run iptables -I DOCKER-USER "${DROP_RULE[@]}" || return 1
  fi
  # Inserted last so it sits first and logs before the DROP.
  if [ "$DRY_RUN" = 1 ] || ! iptables -C DOCKER-USER "${LOG_RULE[@]}" >/dev/null 2>&1; then
    run iptables -I DOCKER-USER "${LOG_RULE[@]}" || return 1
  fi
}

remove_iptables() {
  if [ "$DRY_RUN" = 1 ]; then
    run iptables -D DOCKER-USER "${LOG_RULE[@]}"
    run iptables -D DOCKER-USER "${DROP_RULE[@]}"
    return 0
  fi
  while iptables -C DOCKER-USER "${LOG_RULE[@]}" >/dev/null 2>&1; do
    iptables -D DOCKER-USER "${LOG_RULE[@]}" || return 1
  done
  while iptables -C DOCKER-USER "${DROP_RULE[@]}" >/dev/null 2>&1; do
    iptables -D DOCKER-USER "${DROP_RULE[@]}" || return 1
  done
}

install_nft() {
  local rendered rc=0
  rendered="$(mktemp "${TMPDIR:-/tmp}/amber_edge.XXXXXX")" || return 1
  render_nft "$rendered" || { rm -f "$rendered"; return 1; }
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ nft list ruleset   # forward-hook chains and priorities, printed before loading"
    sed 's/^/  | /' "$rendered"
  else
    echo "forward hooks before loading (check the priority of amber_edge against Docker's):"
    nft list ruleset | grep -E '^table|hook forward' || true
  fi
  run nft -c -f "$rendered" && run nft -f "$rendered" || rc=1
  rm -f "$rendered"
  return "$rc"
}

remove_nft() {
  if [ "$DRY_RUN" = 1 ] || nft list table inet amber_edge >/dev/null 2>&1; then
    run nft delete table inet amber_edge || return 1
  fi
}

# Prints "<rule_present> <drop_packets> <log_packets>".
status_iptables() {
  local present=false listing drop log
  iptables -C DOCKER-USER "${DROP_RULE[@]}" >/dev/null 2>&1 && present=true
  listing="$(iptables -L DOCKER-USER -v -n -x 2>/dev/null)"
  drop="$(printf '%s\n' "$listing" | awk -v s="$SUBNET" -v t=DROP '
    $3 == t && /ctstate/ { for (i = 4; i <= NF; i++) if ($i == s) { n += $1; break } }
    END { print n + 0 }')"
  log="$(printf '%s\n' "$listing" | awk -v s="$SUBNET" -v t=LOG '
    $3 == t && /ctstate/ { for (i = 4; i <= NF; i++) if ($i == s) { n += $1; break } }
    END { print n + 0 }')"
  echo "$present $drop $log"
}

nft_counter() {
  nft list counter inet amber_edge "$1" 2>/dev/null | awk '
    { for (i = 1; i < NF; i++) if ($i == "packets") { print $(i + 1); exit } }'
}

status_nft() {
  local present=false drop log
  if nft list chain inet amber_edge forward 2>/dev/null | grep -F "ip saddr $SUBNET " | grep -Eq 'drop[[:space:]]*$'; then
    present=true
  fi
  drop="$(nft_counter edge_drop)"
  log="$(nft_counter edge_log)"
  echo "$present ${drop:-0} ${log:-0}"
}

write_status() {
  local home dir facts present drop log version
  home="$(amber_home)" || exit $?
  dir="$home/hostfacts"
  if [ "$DRY_RUN" = 1 ]; then
    if [ "$BACKEND" = iptables ]; then
      run iptables -C DOCKER-USER "${DROP_RULE[@]}"
      run iptables -L DOCKER-USER -v -n -x
    else
      run nft list chain inet amber_edge forward
      run nft list counter inet amber_edge edge_drop
      run nft list counter inet amber_edge edge_log
    fi
    echo "+ write $dir/edge_rule.json"
    return 0
  fi
  if [ "$BACKEND" = iptables ]; then facts="$(status_iptables)"; else facts="$(status_nft)"; fi
  read -r present drop log <<EOF
$facts
EOF
  [[ "$drop" =~ ^[0-9]+$ ]] || drop=0
  [[ "$log" =~ ^[0-9]+$ ]] || log=0
  version="$(docker version --format '{{.Server.Version}}' 2>/dev/null)"
  if [[ "$version" =~ ^[0-9A-Za-z][0-9A-Za-z.+_-]*$ ]]; then version="\"$version\""; else version=null; fi
  mkdir -p "$dir" || die 3 "cannot create $dir"
  printf '{"ts": "%s", "backend": "%s", "rule_present": %s, "subnet": "%s", "drop_packets": %s, "log_packets": %s, "docker_version": %s}\n' \
    "$(utc_now)" "$BACKEND" "$present" "$SUBNET" "$drop" "$log" "$version" \
    | write_atomic "$dir/edge_rule.json" || die 3 "cannot write $dir/edge_rule.json"
}

case "$ACTION" in
  install)
    if [ "$BACKEND" = iptables ]; then install_iptables; else install_nft; fi || die 1 "$ACTION failed ($BACKEND)"
    ;;
  remove)
    if [ "$BACKEND" = iptables ]; then remove_iptables; else remove_nft; fi || die 1 "$ACTION failed ($BACKEND)"
    ;;
  status)
    write_status
    ;;
esac
exit 0
