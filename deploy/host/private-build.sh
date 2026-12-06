#!/usr/bin/env bash
# make private-build (DOC3-private_deployment §P.3.10). Connected host only.
#   1. deploy/weights/fetch_weights.py fetch: the pinned candidate CANDIDATE from
#      config/deployment/smoke_candidates.yaml into ${AMBER_HOME}/weights; writes MODEL_FILE,
#      MODEL_SHA256, MODEL_REPO, MODEL_REVISION into the env file (deploy/.env)
#   2. docker compose build
#   3. deploy/host/build_manifest.py: image ids and the weights sha256 into
#      reports/build_manifest.json
# Settings: CANDIDATE (required), CANDIDATES_FILE (optional), AMBER_HOME (environment or .env),
# AMBER_FETCH_PYTHON (default `uv run --frozen --with huggingface_hub==2.5.0 python`), AMBER_PYTHON
# (default python3, for the stdlib-only manifest writer).
# Exit: fetch_weights' code when it fails (1 refused, 2 could not run), 3 build failed,
#       else build_manifest's code (0 written, 2 a value could not be read).
set -o pipefail
SCRIPT_NAME=private-build.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

[ -n "${CANDIDATE:-}" ] || die 2 "set CANDIDATE=<id from config/deployment/smoke_candidates.yaml>"
HOME_DIR="$(amber_home)" || exit $?
read -r -a FETCH_PY <<< "${AMBER_FETCH_PYTHON:-uv run --frozen --with huggingface_hub==2.5.0 python}"
CANDIDATE_ARGS=()
[ -z "${CANDIDATES_FILE:-}" ] || CANDIDATE_ARGS=(--candidates "$CANDIDATES_FILE")

"${FETCH_PY[@]}" "$AMBER_DEPLOY/weights/fetch_weights.py" fetch "${CANDIDATE_ARGS[@]+"${CANDIDATE_ARGS[@]}"}" \
  --candidate "$CANDIDATE" --amber-home "$HOME_DIR" --env-file "$ENV_FILE"
rc=$?
[ "$rc" = 0 ] || die "$rc" "fetch_weights failed (exit $rc); nothing built"

compose build || die 3 "docker compose build failed"

FILES=(-f "$AMBER_DEPLOY/private.yml")
[ "$(host_os)" != Darwin ] || FILES+=(-f "$AMBER_DEPLOY/private.macos.yml")
"${AMBER_PYTHON:-python3}" "$HERE/build_manifest.py" --env-file "$ENV_FILE" \
  --out "${AMBER_BUILD_MANIFEST:-$AMBER_REPO/reports/build_manifest.json}" "${FILES[@]}"
