# Hero demo server (keyless)

The real Amber HTTP app (`create_app`) over the real `Coordinator` and `ProductionRunWiring`, with the
real specialists in deterministic pipeline mode, on the generated SYN-DC1-GEN hero package
(`fixtures/hero/dev`, regenerate with `make gen-hero`).

> Synthetic documents. Deterministic pipeline mode (no model calls). Not a live model.

This sentence is the profile id the console shows (`GET /v1/profile`, the run header).

## Run

    uv run python -m tests.e2e.hero_server --port 8767        # API key: hero-key, 127.0.0.1 only
    cd ui && AMBER_API_URL=http://127.0.0.1:8767 AMBER_API_KEY=hero-key npm run start

On start it registers the hero documents in a temp SQLite store and, unless `--no-seed-runs`, runs three
requests as the operator and prints each run id with its console URL (`http://127.0.0.1:3000/runs/<id>`).
No model, API key or network is used (the server and its test run with every `AMBER_*` variable unset).

## What is real

- Bid leveling through `suite.assess_package` on the five BL documents: 26 findings, 26/26 evidence
  verified, 3 handoffs held at the operator gate (`POLICY_DECISION_NEEDED`).
- Spec/submittal compliance (`/v1/spec_submittal_compliance/check_submittal`): 3 findings, one blocking
  `verdict_deviation_undisclosed`.
- Schedule delivery risk (`/v1/schedule_delivery_risk/assess_delivery_risk`) on the schedule XML. It runs
  without upstream lead-time or compliance results (the generator's `upstream_fixtures` are eval-only
  stand-ins and are not served), so it asks for them as open items.
- `GET /v1/documents/{id}/original` serves the registered originals (PDF/XML) for the evidence viewer.
- The three seeded runs are separate synthetic cases, not one project; the five hero cases are
  independent.

## Not shown

- `lead_time_prediction` (the hero case is a UPS, quantity 1), `vendor_prequalification`: no findings
  without snapshots or model calls, so they are not run.
- `reviewer_challenger`: removed from the registry. BL findings are not written to `FindingRepo`, so the
  reviewer cannot read its targets (`SCOPE_VIOLATION`); the trigger is off rather than faked.
- Approving a BL handoff and re-calling runs `lead_time.check_quote`, which asks for the quote document
  (`DOCUMENT_MISSING`); it produces no estimate.
