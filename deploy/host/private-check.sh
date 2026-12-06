#!/usr/bin/env bash
# make private-check (DOC3-private_deployment §P.3.10): refresh the host facts once, then
# `amber.deployment.cli check` (deployment.check_profile) inside api. The check decides.
# Exit: the check's own code: 0 no blocking finding, 1 blocking finding, 2 could not run.
set -o pipefail
SCRIPT_NAME=private-check.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

OS="$(host_os)"
HOME_DIR="$(amber_home)" || exit 2
SUDO="$(sudo_prefix)"
[ "$OS" = Darwin ] && dev_mode_banner

# shellcheck disable=SC2086  # $SUDO is empty or one word
$SUDO env AMBER_ENV_FILE="$ENV_FILE" AMBER_HOME="$HOME_DIR" AMBER_FW_BACKEND="${AMBER_FW_BACKEND:-}" "$AMBER_DEPLOY/egress/hostfacts.sh" --once \
  || echo "private-check: some host facts were not written; the check fails closed on them" >&2

amber_cli check
rc=$?
case "$rc" in
  0) echo "private-check: no blocking finding" ;;
  1) echo "private-check: blocking finding" >&2 ;;
  *) echo "private-check: check could not run (exit $rc)" >&2; rc=2 ;;
esac
[ "$OS" = Darwin ] && dev_mode_banner
exit "$rc"
