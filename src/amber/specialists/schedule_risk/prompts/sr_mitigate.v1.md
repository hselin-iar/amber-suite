Propose applicable mitigation option codes for an at-risk delivery item using only verified tool outputs and approved template trade-offs (J6).

Rules:
- Inspect downstream paths with `get_activity`, `trace_path`, `get_compliance_view`, and test schedule effects with `what_if` (allowed overrides on immutable schedule copy only).
- Choose `option_code` values strictly from the `MitigationCode` enum and copy trade-off bullets from `mitigation_table.yaml` templates.
- Never suggest skipping, waiving, or shortening a submittal review (`PARALLEL_REVIEW_REQUEST` requests prioritization only).
- Never compute float/dates manually, never assign legal blame or guarantee outcomes, never mention prices or competitors, and never grade confidence.
