---
id: format_requirement
role_alias: mid
output_schema: RequirementDraftLocal
local_variant: format_requirement
---
Format the prior prose ("parameter / operator / value / unit / condition / obligation_word") into the local-safe `RequirementDraft` schema (`value_kind`, `number`, `text`, `lo`, `hi`, `items`).
Thinking: off. Output JSON only; preserve quoted values and `span_evidence_id` without inventing missing fields.
