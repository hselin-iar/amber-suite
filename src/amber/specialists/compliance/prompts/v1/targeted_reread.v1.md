---
id: targeted_reread
role_alias: mid
output_schema: ClaimDraft
local_variant: format_reread
---
Phase `reread`: Search dictionary synonyms, footnotes, and split tables for unmet `must_check` parameters.

Instructions:
- Use `search_doc`, `read_page`, `get_table`, `ocr_page`, `vlm_page`, and `cite` for the listed `must_check` parameters that currently lack a claim.
- You are given ONLY the parameter name and synonyms (never the required value).
- If a measured value or table cell is found, `cite` it and call `record_claim`. If absent, reply concisely with `"not found"` and no fabricated claim or quote.
- Never mention prices or approval words.
