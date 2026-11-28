# AGENTS — specialists/product_discovery (Track C: Arya, Codex)

Scope: this folder only. Specialist id `product_discovery`, tool prefix `product_discovery.`, tier T2. Contract module `core/contract/tasks/product_discovery.py`; panel `ui/src/panels/product_discovery/`; rule pack `config/rulepacks/product_discovery.yaml`.
Your steps: `docs/DOC4/DOC4-trackC.md` C5, C6, C7, C8, C9, C10, C11, C12 (switching on C1's live providers only), C13, C14. Read the current step block only.
DOC3 for this specialist: `docs/DOC3-specialists/DOC3-product_discovery.md`, by `## §P.n` heading only (never the whole file). Seams: its `§P.14` Seam registry; the receiver owns the model.
Rules (full list in root AGENTS.md): extend only through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; never override `BaseSpecialist.run()`. No import of another specialist or of `amber.deployment` internals. No HTTP client or LLM SDK here: `ctx.fetch`, `ctx.llm`, `ctx.clock`, `ctx.docs`, `ctx.findings` only. Every threshold lives in `config/rulepacks/<folder>.yaml` with a `basis`. Never invent a field, enum member, finding type, tool name or evidence id that your DOC3 `§P.2` does not define.
Specific: Bounded agentic search loop. Never store Brave results. "equivalent" and "guaranteed" never appear in an enum, status or statement. Private mode registers only `search_snapshot`.
Outside this folder, edit only the targets your current step lists; a shared-file line goes in the PR flagged "shared line".
