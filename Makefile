# Amber Specialist Suite. Targets named in DOC4.md §4.3/§4.4.
# Built: setup, test, gates, schemas, test-contract, test-integration, test-seams, demo, db-upgrade, gen, eval, eval-sealed, ui, ui-api, ui-demo-run, ui-check, ui-e2e, private-build, private-up, private-down, private-check, private-egress-rule, redteam, private-proof, private-smoke, private-parity. A13 targets refuse a decision report on macOS.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
UV ?= uv
RUN := $(UV) run --frozen
PY ?= $(RUN) python

.PHONY: setup test gates schemas test-contract test-integration test-seams eval eval-sealed \
        gen gen-hero ui ui-api ui-demo-run ui-check ui-install ui-e2e demo db-upgrade lt-select-pool \
        private-build private-up private-down private-check private-proof private-smoke private-parity \
        private-egress-rule redteam

define not_built
	@echo "make $@: not built (step $(1))" >&2; exit 1
endef

setup:
	$(UV) sync --frozen
	$(RUN) python -m amber.generator.hero --out fixtures/hero --seed 2026

gen-hero:
	$(RUN) python -m amber.generator.hero --out fixtures/hero --seed 2026

test:
	$(RUN) pytest

# CI gates (DOC4 A1). The contract guard reads CONTRACT_GUARD_BASE and PR_LABELS (CI sets both).
gates:
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) pyright
	$(RUN) lint-imports
	$(RUN) pytest tests/gates -q
	$(RUN) python -m tests.gates.contract_guard

# JSON Schemas, ui/src/contract TS types (npx json-schema-to-typescript) and the schema snapshot.
schemas:
	$(RUN) python -m amber.core.contract.export
	$(RUN) python -m amber.specialists.reviewer.flat

test-contract:
	$(RUN) pytest tests/contract -q
# `make test-integration SPECIALIST=compliance` narrows to tests/integration/<specialist>.
test-integration:
	$(RUN) pytest tests/integration$(if $(SPECIALIST),/$(SPECIALIST)) -q
# Every fixtures/seams/*.json through the coordinator's handoff routing (A8; CHECKPOINT 3).
test-seams:
	$(RUN) pytest tests/integration/coordinator/test_seams.py -q
# Eval (A9). `make eval SPLIT=dev [SPECIALIST=] [ABLATION=A9] [MODE=pipeline]`; TOY=1 runs the
# framework self-test (toy family + toy specialist). The sealed split is refused here.
SPLIT ?= dev
MODE ?= agentic
EVAL_SPLITS = $(if $(TOY),--splits config/eval/toy_splits.yaml --plugin tests.integration.eval.toy_plugin)
EVAL_ARGS = --mode $(MODE) $(if $(SPECIALIST),--specialist $(SPECIALIST)) \
            $(foreach a,$(ABLATION),--ablation $(a)) $(EVAL_SPLITS)
eval:
	@if [ "$(SPLIT)" = "sealed" ]; then echo "make eval: the sealed split runs only through make eval-sealed" >&2; exit 2; fi
	$(RUN) python -m amber.eval run --split $(SPLIT) $(EVAL_ARGS)
# Sealed (after SP11): needs the explicit flag and the committed pre-registration hash.
eval-sealed:
	@if [ -z "$(PREREG_HASH)" ]; then echo "make eval-sealed: set PREREG_HASH to the committed config/eval/prereg.lock hash" >&2; exit 2; fi
	$(RUN) python -m amber.eval run --split sealed --i-know-this-is-sealed --prereg-hash $(PREREG_HASH) $(EVAL_ARGS)
# Generate cases to disk: `make gen FAMILY=toy.rated_value SPLIT=dev SEEDS=0-5` (default: all families).
gen:
	$(RUN) python -m amber.generator --family $(or $(FAMILY),all) --split $(SPLIT) --seeds $(or $(SEEDS),0-39) --out cases
# Operator console (A11).
# `make ui`: build and start the console on http://127.0.0.1:3000 against a local Amber API
# (default the A8 demo server: `make ui-api` in another terminal, or `uv run python -m
# tests.integration.coordinator.demo --serve`). The console proxies /api/v1/* to AMBER_API_URL
# (local hosts only) with AMBER_API_KEY; no network, no keys beyond the local demo key.
# `make ui-api`: the A8 demo server on :8765. `make ui-api E2E=1`: the console e2e server instead
# (same real HTTP app plus the recorded review run, its PDF and the answer stand-in; key e2e-key).
# `make ui-check`: typecheck (tsc --strict), lint, Vitest (incl. the reducer golden test), build,
# no-CDN/no-remote-font scan. `make ui-e2e`: the four Playwright flows (needs Chromium once:
# `cd ui && npx playwright install chromium`).
NPM ?= npm
AMBER_API_URL ?= http://127.0.0.1:8765
AMBER_API_KEY ?= $(if $(E2E),e2e-key,demo-key)
ui-install:
	@if [ ! -d ui/node_modules ]; then cd ui && $(NPM) ci --no-audit --no-fund; fi
ui: ui-install
	cd ui && $(NPM) run build
	cd ui && AMBER_API_URL=$(AMBER_API_URL) AMBER_API_KEY=$(AMBER_API_KEY) $(NPM) run start
ui-api:
	$(if $(E2E),$(RUN) python -m tests.e2e.server --port 8765,$(RUN) python -m tests.integration.coordinator.demo --serve)
# Start one toy run on the demo API and print its console URL: `make ui-demo-run [SIZE=large]`
# (large: each handoff waits behind the operator gate, so the run ends needs_human).
SIZE ?= medium
ui-demo-run:
	@$(RUN) python -m tests.e2e.demo_body $(SIZE) > .ui-demo-run.json
	@curl -sf -H 'x-api-key: $(AMBER_API_KEY)' -H 'content-type: application/json' \
	  --data @.ui-demo-run.json $(AMBER_API_URL)/v1/bid_leveling/level_bids \
	  | $(RUN) python -m tests.e2e.demo_body --print-url
	@rm -f .ui-demo-run.json
ui-check: ui-install
	cd ui && $(NPM) run typecheck
	cd ui && $(NPM) run lint
	cd ui && $(NPM) test
	cd ui && $(NPM) run build
	cd ui && $(NPM) run check:offline
ui-e2e: ui-install
	cd ui && $(NPM) run build
	cd ui && $(NPM) run e2e
# A8: the coordinator on the toy chain with the Small-vs-Large comparison (A14 adds the hero
# package). `uv run python -m tests.integration.coordinator.demo --serve` serves HTTP on :8765.
demo:
	$(RUN) python -m tests.integration.coordinator.demo
# Store migrations to head (A3). AMBER_DB_URL overrides the default sqlite:///data/amber.db.
db-upgrade:
	$(RUN) python -m amber.core.store.migrate upgrade
# Private deployment (A12 12e; DOC3-private_deployment §P.3.10). Scripts in deploy/host and
# deploy/egress only start, stop and record facts; `amber.deployment.cli` inside api decides.
# Settings come from deploy/.env (template deploy/.env.example). On macOS private-up/down/check run
# DEV MODE (deploy/private.macos.yml, native llama-server, no host rule): NOT A PROOF.
# `make private-build CANDIDATE=<id>` (connected host): pinned weights, image build,
# reports/build_manifest.json. `make private-down [KEEP_RULE=1]`. Profile switch (PD-22):
# `deploy/host/switch-profile.sh <target>` (only `private` has a compose file).
# `make private-egress-rule ACTION=install|remove|status [DRY_RUN=1]`: the Linux host rule (sudo).
SUDO ?= sudo
private-build:
	deploy/host/private-build.sh
private-up:
	deploy/host/private-up.sh
private-down:
	deploy/host/private-down.sh
private-check:
	deploy/host/private-check.sh
private-egress-rule:
	@case "$(ACTION)" in install|remove|status) ;; *) echo "make private-egress-rule: ACTION=install|remove|status" >&2; exit 2 ;; esac
	$(if $(DRY_RUN),deploy/egress/edge_rule.sh $(ACTION) --dry-run,$(SUDO) deploy/egress/edge_rule.sh $(ACTION))
redteam:
	$(RUN) pytest tests/redteam -q
# A13: the proof, the GPU smoke test and the parity run. On macOS (DEV MODE) none of them writes
# a decision report.
define not_built_a13
	@if [ "$$(uname -s)" = Darwin ]; then echo "make $@: DEV MODE (macOS): no decision report is written on this host" >&2; fi
	$(call not_built,A13)
endef
# DRY_RUN=1 evaluates recorded synthetic fixtures (capture + audit envelope): never a proof.
PROOF_FIXTURES := tests/fixtures/deployment/proof
private-proof:
	@if [ "$$(uname -s)" = Darwin ]; then echo "make $@: DEV MODE (macOS): no decision report is written on this host" >&2; fi
ifdef DRY_RUN
	$(PY) -m amber.deployment.cli proof --dry-run --tool pktmon --input $(PROOF_FIXTURES)/pktmon_clean.txt --compose-cidr 172.28.0.0/16 --capture-id CAP-SYN-DRYRUN --window-file $(PROOF_FIXTURES)/capture_window.env --audit-envelope $(PROOF_FIXTURES)/audit_run_clean.envelope.json --net-off-confirmed --host-os "$$(uname -s)"
else
	@if [ "$$(uname -s)" = Darwin ]; then exit 2; fi
	@if [ -z "$(DURATION)" ]; then echo "make $@: needs DURATION=<seconds> covering the network-off run" >&2; exit 2; fi
	deploy/proof/capture_linux.sh --duration "$(DURATION)"
endif
# GPU smoke screening (A13; DOC3-private_deployment §P.3.13). Requires pinned candidates &
# protocol.lock on a Linux/WSL NVIDIA host; DRY_RUN=1 prints the readiness summary and shortlist.
private-smoke:
	@if [ "$$(uname -s)" = Darwin ]; then echo "make $@: DEV MODE (macOS): no decision report is written on this host" >&2; fi
ifdef DRY_RUN
	$(PY) -m amber.deployment.cli smoke --dry-run --no-require-lock --host-os "$$(uname -s)"
else
	@if [ "$$(uname -s)" = Darwin ]; then exit 2; fi
	$(PY) -m amber.deployment.cli smoke --register
endif
# Compare step of the parity run (A13 row 16). The two eval runs (cloud with BYOK keys, private on
# the reference box GPU) are produced by `make eval` there; this target never starts or fakes them.
# DRY_RUN=1 compares the recorded synthetic fixtures and writes no report.
PARITY_FIXTURES := tests/fixtures/deployment/parity
private-parity:
	@if [ "$$(uname -s)" = Darwin ]; then echo "make $@: DEV MODE (macOS): no decision report is written on this host" >&2; fi
ifdef DRY_RUN
	$(PY) -m amber.deployment.cli compare --dry-run --eval-dir $(PARITY_FIXTURES)/eval --baseline-eval "$$(cat $(PARITY_FIXTURES)/baseline_id)" --candidate-eval "$$(cat $(PARITY_FIXTURES)/candidate_id)" --case-set-hash "$$(cat $(PARITY_FIXTURES)/case_set_hash)" --resamples 200 --host-os "$$(uname -s)"
else
	@if [ "$$(uname -s)" = Darwin ]; then exit 2; fi
	@if [ -z "$(BASELINE)" ] || [ -z "$(CANDIDATE)" ] || [ -z "$(CASE_SET_HASH)" ]; then echo "make $@: needs BASELINE=<eval_run_id> CANDIDATE=<eval_run_id> CASE_SET_HASH=sha256:<hex> from eval runs on the reference box" >&2; exit 2; fi
	$(PY) -m amber.deployment.cli compare --baseline-eval "$(BASELINE)" --candidate-eval "$(CANDIDATE)" --case-set-hash "$(CASE_SET_HASH)" --register
endif

# C2 development-only pool selection.
lt-select-pool:
	$(RUN) python -m amber.specialists.lead_time.cli select-pool --split dev --input "$(CASES)" --decided-at "$(DECIDED_AT)" --seed "$(SEED)"
