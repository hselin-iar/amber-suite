#!/usr/bin/env bash
# Host half of the profile switch (PD-22; DOC3-private_deployment §P.3.7).
# Usage: switch-profile.sh <target_profile_id>
#   1. the target needs a compose file in deploy/: only `private` has one (deploy/private.yml);
#      any other target is refused, nothing is read or changed
#   2. `amber.deployment.cli verify-switch --request /var/amber/requests/switch_request.json` in
#      api must exit 0 and print exactly the target (the api checks the decision: present, fresh,
#      hash equal)
#   3. wait until GET /v1/health (through the console, AMBER_HEALTH_URL) reports active_runs == 0
#      (in-flight runs keep their profile_hash, RT-C19); poll SWITCH_POLL_S (5), give up after
#      SWITCH_WAIT_S (900)
#   4. verify-switch again (the decision may have expired while waiting)
#   5. restart: private-down.sh with KEEP_RULE=1, then private-up.sh
# Anything that cannot be read stops the switch with nothing changed.
# Exit: 0 restarted (private-up's own code otherwise), 1 refused, 2 could not read or run,
#       4 runs still active at the deadline.
set -o pipefail
SCRIPT_NAME=switch-profile.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

REQUEST="/var/amber/requests/switch_request.json"
HEALTH_URL="${AMBER_HEALTH_URL:-$CONSOLE_URL/api/v1/health}"
WAIT_S="${SWITCH_WAIT_S:-900}"
POLL_S="${SWITCH_POLL_S:-5}"

[ $# -eq 1 ] || die 2 "usage: switch-profile.sh <target_profile_id>"
TARGET="$1"
[[ "$TARGET" =~ ^[a-z][a-z0-9_]{1,31}$ ]] || die 2 "not a profile id: $TARGET"
[[ "$WAIT_S" =~ ^[0-9]+$ ]] || die 2 "SWITCH_WAIT_S must be a non-negative integer"
[[ "$POLL_S" =~ ^[1-9][0-9]*$ ]] || die 2 "SWITCH_POLL_S must be a positive integer"

case "$TARGET" in
  private) ;;
  *)
    die 1 "no compose file for profile '$TARGET': deploy/ has only the private stack (private.yml), so the host cannot restart into '$TARGET'. Switch not performed; the decision stays pending."
    ;;
esac

verify() {
  local out rc
  out="$(amber_cli verify-switch --request "$REQUEST")"
  rc=$?
  case "$rc" in
    0) ;;
    1) die 1 "verify-switch refused the request (reason above); switch not performed" ;;
    *) die 2 "verify-switch could not run (exit $rc); switch not performed" ;;
  esac
  [ "$out" = "$TARGET" ] || die 1 "the recorded request is for '$out', not '$TARGET'; switch not performed"
}

# Prints active_runs from one /v1/health read; returns 1 when it cannot be read.
active_runs() {
  local body n
  body="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)" || return 1
  n="$(printf '%s' "$body" | grep -oE '"active_runs"[[:space:]]*:[[:space:]]*[0-9]+([[:space:],}]|$)' | grep -oE '[0-9]+')"
  [[ "$n" =~ ^[0-9]+$ ]] || return 1
  echo "$n"
}

verify

start="$(date +%s)"
while :; do
  runs="$(active_runs)" || die 2 "cannot read active_runs from $HEALTH_URL; switch not performed"
  [ "$runs" = 0 ] && break
  now="$(date +%s)"
  if [ $((now - start)) -ge "$WAIT_S" ]; then
    die 4 "$runs run(s) still active after ${WAIT_S}s; switch not performed"
  fi
  echo "switch-profile: waiting for $runs active run(s) to finish"
  sleep "$POLL_S"
done

verify

echo "switch-profile: restarting the stack for profile '$TARGET'"
KEEP_RULE=1 "$HERE/private-down.sh" || die 2 "private-down failed; check the stack by hand"
"$HERE/private-up.sh"
