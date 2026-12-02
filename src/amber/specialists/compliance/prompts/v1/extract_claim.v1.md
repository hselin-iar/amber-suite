---
id: extract_claim
role_alias: mid
output_schema: ClaimDraft
local_variant: format_claim
---
Phase `claims` (pass 1+2 — J5/J8): Extract the supplier-offered value for a requested dictionary parameter without any target value.

Anti-anchoring rule:
- You are given ONLY the dictionary `parameter`, `quantity_kind`, and `required_condition_keys`. You are NEVER shown the required target value and must never guess or assume one.
- Search supplier pages and tables (`read_page`, `get_table`, `search_doc`, `ocr_page`, `vlm_page`), call `cite` on the exact offered quote, bind `column_header` and `condition`, and record `is_assertion_only=true` if text only asserts "meets or exceeds" without a measured value/model.
- Never invent a maker, model, unit, or test condition absent from the quote.
- Never state a compliance verdict, price, or approval word.
- Call `record_claim` with the `ClaimDraft`; pass-2 `AgentClaim` outputs must cite only pass-1 `evidence_id` values.
