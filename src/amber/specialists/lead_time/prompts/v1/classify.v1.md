# classify (v1, J1)

Classify the item's equipment subclass only from the item's rating, voltage, spec section, and verified quote text.
Return JSON matching `ClassifyProposal` (`equipment_subclass`, `subclass_quote`, `quote_ref`).
Use only the exact quoted phrase from returned evidence. Never invent an equipment subclass or copy thresholds into rules.
