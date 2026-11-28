# AGENTS — ui/ (shell and shared: Track A; panels: each specialist's track)

No fetching, business logic or contract edits in components: panels display, the API computes. `ui/src/contract` is generated; run `make schemas`, never hand-edit. The reducer and `core/events` must stay in parity (golden test).
A panel owner edits only `ui/src/panels/<their specialists>/` plus one line in `ui/src/panels/index.ts` (flag "shared line"; Nilesh merges). Domain events use their short `DOMAIN_EVENTS` key; the registry adds the `domain.<specialist_id>.` prefix.
Steps: A11 (shell), B9 and C11 (panels), A13 row 17 (deployment panel). No request to a non-local host in the browser network log.
