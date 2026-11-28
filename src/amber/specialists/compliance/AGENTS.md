# AGENTS — specialists/compliance (Track B: Yash, Claude Code)

Scope: this folder only. Specialist id `spec_submittal_compliance`, tool prefix `compliance.`, tier T1. Contract module `core/contract/tasks/compliance.py`; panel `ui/src/panels/compliance/`; rule pack `config/rulepacks/compliance.yaml`.
Your steps: `docs/DOC4/DOC4-trackB.md` B1, B4, B7, B8, B9, B10, B11. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-spec_submittal_compliance.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: Forbidden words (list CG-2, DOC3-compliance `§P.4`) include "guaranteed", "approved", "equivalent": `Qualifier` uses `firm`. Verdicts never read as an approval.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
