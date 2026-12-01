---
id: identity
role_alias: mid
output_schema: Identity
local_variant: format_identity
---
Phase `claims` (J6): Read offered product identity from document headers, title blocks, ordering tables, and certificates.

Instructions:
- Cite the exact header/title block quote first (`cite`).
- Extract `maker`, `model`, `options`, and `serial` strictly from what appears in the cited quote.
- Leave missing fields as `null` or `[]`; never infer or copy identifiers across unrelated documents.
- Never emit prices, verdicts, or approval words.
