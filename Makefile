# Amber Specialist Suite. Targets named in DOC4.md §4.3/§4.4.
# Built: setup, test, gates, schemas. Every other target exits non-zero until its step lands.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
UV ?= uv
RUN := $(UV) run --frozen

.PHONY: setup test gates schemas test-contract test-integration test-seams eval eval-sealed \
        gen ui ui-e2e demo db-upgrade private-up private-check private-proof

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

# Contract models and their exporter arrive in A2; until then there is nothing to generate.
schemas:
	@echo "make schemas: no contract models yet (exporter lands in step A2); nothing generated"

test-contract:
	$(call not_built,A2)
test-integration:
	$(call not_built,A6)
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
db-upgrade:
	$(call not_built,A3)
private-up:
	$(call not_built,A13)
private-check:
	$(call not_built,A12)
private-proof:
	$(call not_built,A13)
