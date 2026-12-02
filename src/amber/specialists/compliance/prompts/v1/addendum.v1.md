---
id: addendum
role_alias: mid
output_schema: AddendumOp
local_variant: format_addendum
---
Phase `build` (J4): Classify an addendum clause against shortlisted candidate `requirement_id` values.

Instructions:
- Inspect the `<doc_{run_tag}>` addendum quote (`cite` first if not yet cited).
- Output one `AddendumOp` (`op`: `"modify"` | `"delete"` | `"add"`, `addendum_document_id`, `evidence_id`, `target_requirement_id`, and `new_draft` for `"modify"`/`"add"`).
- Call `apply_addendum_op` to queue the operation in issue order.
- Do not invent requirement ids outside the code-shortlisted candidates or issue approvals.
