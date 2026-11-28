# AGENTS — specialists/bid_leveling (Track B: Yash, Claude Code)

Scope: this folder only. Specialist id `bid_leveling`, tool prefix `bid_leveling.`, tier T1. Contract module `core/contract/tasks/bid_leveling.py`; panel `ui/src/panels/bid_leveling/`; rule pack `config/rulepacks/bid_leveling.yaml`.
Your steps: `docs/DOC4/DOC4-trackB.md` B3, B6, B7, B8, B9, B10, B11. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-bid_leveling.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: Price gate (DOC3-bid_leveling `§P.5`): never put price text in a prompt and never read a price field without `access.price_view`. If a step seems to need it, stop and open a BLOCKED report. Send `company_id` (not `vendor_id`) in handoffs.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
