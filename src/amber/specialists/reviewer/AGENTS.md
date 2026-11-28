# AGENTS — specialists/reviewer (Track A: Nilesh, Claude Code)

Scope: this folder only. Specialist id `reviewer_challenger`, tool prefix `reviewer.`, tier T3. Contract module `core/contract/tasks/reviewer.py`; panel `ui/src/panels/reviewer/`; rule pack `config/rulepacks/reviewer.yaml`.
Your steps: `docs/DOC4/DOC4-trackA.md` A10. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-reviewer_challenger.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: Tools: `reviewer.review_findings`, `reviewer.check_consistency`, `reviewer.challenge_pairwise`. Price goes to the reviewer in cloud for bid-leveling pairwise only if Q-10 is decided yes (default no). Rubric, severity map and answer keys are Sohan's; until delivered they are `tune on dev` and unsealed.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
