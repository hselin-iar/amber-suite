Format the candidate link analysis into a valid JSON object matching the `LinkClaim` schema.

Rules:
- Emit JSON only; thinking is off.
- Copy exact `item_id`, `activity_ref`, `chain_stage`, `link_basis`, and collected `evidence_ids` from the step A analysis and tool results.
- Never fabricate an `activity_ref` or `evidence_id`.
