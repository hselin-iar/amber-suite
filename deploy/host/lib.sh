# Shared helpers for deploy/host/*.sh and deploy/egress/*.sh (sourced, never run).
# bash 3.2 (macOS) and Linux bash. No policy here: helpers read settings, build the compose
# command and run the frozen `amber.deployment.cli` commands inside `api`; callers act on exit codes.
#
# Environment (all optional):
#   AMBER_ENV_FILE  the .env read for keys (default deploy/.env); only the keys a script needs are
#                   read, the file is never sourced
#   AMBER_SUDO      prefix for root-only commands on Linux (default `sudo`; empty when uid 0)
#   AMBER_PYTHON    python used for deploy/weights/fetch_weights.py (default python3)

AMBER_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AMBER_DEPLOY="$AMBER_REPO/deploy"
ENV_FILE="${AMBER_ENV_FILE:-$AMBER_DEPLOY/.env}"
CONSOLE_URL="http://127.0.0.1:3000"

die() {
  local code="$1"
  shift
  echo "${SCRIPT_NAME:-amber}: $*" >&2
  exit "$code"
}

# env_get KEY: the value of KEY, from the environment when set, else the last `KEY=` line of
# $ENV_FILE with one pair of surrounding quotes removed. Prints nothing when absent.
env_get() {
  local key="$1" line value
  if [ -n "${!key:-}" ]; then
    printf '%s' "${!key}"
    return
  fi
  [ -r "$ENV_FILE" ] || return 0
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?$key=" "$ENV_FILE" | tail -n 1)"
  [ -n "$line" ] || return 0
  value="${line#*=}"
  value="${value%"${value##*[![:space:]]}"}"
  case "$value" in
    \"*\") value="${value#\"}"; value="${value%\"}" ;;
    \'*\') value="${value#\'}"; value="${value%\'}" ;;
  esac
  printf '%s' "$value"
}

# need_key KEY: env_get KEY or exit 2 when it is empty or still a <placeholder>.
need_key() {
  local value
  value="$(env_get "$1")"
  case "$value" in
    ""|"<"*) die 2 "set $1 in $ENV_FILE (deploy/.env.example has the template)" ;;
  esac
  printf '%s' "$value"
}

# amber_home: AMBER_HOME, required to be an absolute path.
amber_home() {
  local home
  home="$(need_key AMBER_HOME)" || exit $?
  case "$home" in
    /*) printf '%s' "${home%/}" ;;
    *) die 2 "AMBER_HOME must be an absolute path" ;;
  esac
}

valid_ipv4_cidr() {
  [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})/([0-9]{1,2})$ ]] || return 1
  local i
  for i in 1 2 3 4; do
    [ "${BASH_REMATCH[$i]}" -le 255 ] || return 1
  done
  [ "${BASH_REMATCH[5]}" -le 32 ]
}

host_os() {
  uname -s
}

# Prints the root-command prefix: empty when already root or off Linux, else $AMBER_SUDO.
sudo_prefix() {
  if [ "$(host_os)" != Linux ] || [ "$(id -u)" = 0 ]; then
    return 0
  fi
  printf '%s' "${AMBER_SUDO-sudo}"
}

# compose ARGS...: docker compose over the private stack (plus the macOS dev override on Darwin).
compose() {
  local files=(-f "$AMBER_DEPLOY/private.yml")
  if [ "$(host_os)" = Darwin ]; then
    files+=(-f "$AMBER_DEPLOY/private.macos.yml")
  fi
  docker compose "${files[@]}" --env-file "$ENV_FILE" "$@"
}

# amber_cli CMD ARGS...: the frozen interface; exit 0/1/2 as documented by amber.deployment.cli.
amber_cli() {
  compose exec -T api python -m amber.deployment.cli "$@"
}

utc_now() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}

# write_atomic PATH: stdin to PATH via a temp file in the same directory (mode 0644).
write_atomic() {
  local final="$1" tmp
  tmp="$(dirname "$final")/.$(basename "$final").$$"
  if cat > "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$final"; then
    return 0
  fi
  rm -f "$tmp" 2>/dev/null
  return 1
}

dev_mode_banner() {
  cat >&2 <<'EOF'
################################################################################
##                                                                            ##
##   DEV MODE: NOT A PROOF                                                    ##
##   macOS / Docker Desktop: no host egress rule, llama-server runs natively  ##
##   on this Mac (Metal). Nothing measured here is evidence for a decision.   ##
##                                                                            ##
################################################################################
EOF
}
