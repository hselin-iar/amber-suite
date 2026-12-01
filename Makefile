# Amber Specialist Suite. Targets named in DOC4.md §4.3/§4.4.
# Built: setup, test, gates, schemas, test-contract, test-integration, test-seams, demo, db-upgrade, gen, eval, eval-sealed. Every other target exits non-zero until its step lands.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
UV ?= uv
RUN := $(UV) run --frozen

.PHONY: setup test gates schemas test-contract test-integration test-seams eval eval-sealed \
        gen ui ui-e2e demo db-upgrade private-up private-check private-proof lt-select-pool

define not_built
	@echo "make $@: not built (step $(1))" >&2; exit 1
endef

setup:
	$(UV) sync --frozen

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
ui:
	$(call not_built,A11)
ui-e2e:
	$(call not_built,A11)
# A8: the coordinator on the toy chain with the Small-vs-Large comparison (A14 adds the hero
# package). `uv run python -m tests.integration.coordinator.demo --serve` serves HTTP on :8765.
demo:
	$(RUN) python -m tests.integration.coordinator.demo
# Store migrations to head (A3). AMBER_DB_URL overrides the default sqlite:///data/amber.db.
db-upgrade:
	$(RUN) python -m amber.core.store.migrate upgrade
private-up:
	$(call not_built,A13)
private-check:
	$(call not_built,A12)
private-proof:
	$(call not_built,A13)

# C2 development-only pool selection.
lt-select-pool:
	$(RUN) python -m amber.specialists.lead_time.cli select-pool --split dev --input "$(CASES)" --decided-at "$(DECIDED_AT)" --seed "$(SEED)"
