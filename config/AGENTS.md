# AGENTS — config/

Every threshold, weight or band lives here, in `rulepacks/<specialist>.yaml`, with a `basis`; a value without one fails the loader. Values marked `no_public_default` stay placeholders until the person named in DOC4.md `§4.5` signs them. Never choose such a value yourself, and never put one in code.
Shared files (`models.yaml`, `sources.yaml`, `licences.yaml`) take append-only blocks per specialist; Track A merges. `models.yaml` private block and `checker` entry change only through the SP10 smoke decision.
No API keys or real client data. Datasets are committable only if `licences.yaml` says so; no GPL/AGPL, no LiteLLM.
