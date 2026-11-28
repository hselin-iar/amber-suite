# AGENTS — specialists/schedule_risk (Track B: Yash, Claude Code)

Scope: this folder only. Specialist id `schedule_delivery_risk`, tool prefix `schedule_risk.`, tier T1. Contract module `core/contract/tasks/schedule_risk.py`; panel `ui/src/panels/schedule_risk/`; rule pack `config/rulepacks/schedule_risk.yaml`.
Your steps: `docs/DOC4/DOC4-trackB.md` B2, B5, B7, B8, B9, B10, B11. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-schedule_delivery_risk.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: The folder, contract module and rule pack are `schedule_risk`, never `schedule_delivery_risk`. Rule ids are `SR-n`, handoff reasons `SR-HO-n`. The MPXJ adapter (`adapters/jvm.py`) waits on the licence decision in DOC4.md `§4.5`.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
