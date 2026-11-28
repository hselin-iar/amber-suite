# AGENTS — specialists/lead_time (Track C: Arya, Codex)

Scope: this folder only. Specialist id `lead_time_prediction`, tool prefix `lead_time.`, tier T1. Contract module `core/contract/tasks/lead_time.py`; panel `ui/src/panels/lead_time/`; rule pack `config/rulepacks/lead_time.yaml`.
Your steps: `docs/DOC4/DOC4-trackC.md` C2, C6, C7, C8, C9, C10, C11, C13, C14. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-lead_time_prediction.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: Delivery clocks use `ClockStart`; regions use `Region` only with a postal code or ISO subdivision, otherwise `origin_country: str`. An ONLINE request in private mode returns `EGRESS_DENIED`; live access goes only through `ctx.fetch`.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
