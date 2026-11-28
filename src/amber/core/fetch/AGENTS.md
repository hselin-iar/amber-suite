# AGENTS — core/fetch/ (Track C: Arya, Codex)

Step C1, then C12 for live adapters (`docs/DOC4/DOC4-trackC.md`). With `core/llm`, this is the only place that creates an HTTP client. It exposes `get_http_client(caller, purpose)` and the source policy; everyone else uses `ctx.fetch`. Never import `httpx`, `requests` or `urllib` anywhere else.
OFFLINE fixtures only until the source terms are checked and C12 starts; live adapters stay off. Never store Brave results. Source terms and `config/sources.yaml` blocks are append-only, one block per specialist.
Snapshot manifests live under `data/snapshots/`; hashes come from Sohan and Arya, never invented.
