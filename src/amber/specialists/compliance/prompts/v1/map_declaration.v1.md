---
id: map_declaration
role_alias: mid
output_schema: DeclarationDraft
local_variant: format_declaration
---
Phase `claims` (J7): Map transmittal variation/exception lines to existing `requirement_id` values.

Instructions:
- Cite the transmittal declaration line first (`cite`).
- Select matching `requirement_ids` from the provided active requirement summary list and set `mapping_basis` (`"explicit_article_ref"`, `"parameter_named"`, or `"general_statement"`).
- Call `record_declaration` with the `DeclarationDraft`.
- Do not fabricate requirement IDs, approve deviations, or mention prices.
