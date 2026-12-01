# Amber Specialist Suite. Targets named in DOC4.md §4.3/§4.4.
# Built: setup, test, gates, schemas, test-contract, test-integration, db-upgrade. Every other target exits non-zero until its step lands.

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
test-seams:
	$(call not_built,A6)
eval:
	$(call not_built,A9)
eval-sealed:
	$(call not_built,A9)
gen:
	$(call not_built,A9)
ui:
	$(call not_built,A11)
ui-e2e:
	$(call not_built,A11)
demo:
	$(call not_built,A14)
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
