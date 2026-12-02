---
id: type_requirement
role_alias: mid
output_schema: RequirementDraft
local_variant: format_requirement
---
Phase `build` (pass 2 — J2/J3): Convert one pass-1 cited requirement span (`span_evidence_id`) into a typed `RequirementDraft`.

Instructions:
- Call `lookup_dictionary(term, equipment_class)` first to map to the closed parameter dictionary. If no entry matches cleanly, use `parameter="unmapped"`.
- Bind `span_evidence_id` strictly to a pass-1 `evidence_id`.
- Preserve `obligation_word` (`shall`, `must`, `minimum`, `maximum`, `should`, `may`, `none`), `operator`, `value`, `unit`, `condition`, and `edition_printed` exactly as quoted.
- Never fill blanks, choose bracket options, invent units/conditions, or emit forbidden words/prices.
- Call `record_requirement` with the single `RequirementDraft` and fix any `LocatedError` feedback if returned.
