# AGENTS — core/ (Track A: Nilesh, Claude Code; `fetch/` is Track C)

Layers flow one way: `contract` and `domain` at the bottom; specialists and `servers/` depend on core, never the reverse. `core/fetch` and `core/llm` are the only places that create an HTTP client or call a model.
Time from `ctx.clock`; no `datetime.now()`. IDs only through `core/contract/ids.py` (`subject_key(subject_family, subject_ids)`; no verdict, status, band or evidence id inside it).
`core/specialist.py`, `ports.py`, `errors.py`, `wiring.py` are Track A's. A specialist track needing a change there opens a sync or contract PR.
Steps: Track A's A2-A8 (other tracks do not edit this folder). Read the DOC3-overall section the step names (`§3.2-§3.11`), by heading.
