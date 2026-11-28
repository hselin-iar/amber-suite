# AGENTS — fixtures/

Synthetic data only; never real client data. Seam fixtures: `fixtures/seams/<handoff-id>.json` (DOC3 handoff id, for example BL-HO-1, PQ-HO-2); REVIEW_REQUESTED senders without a numbered id use `<SENDER>-REVIEW_REQUESTED.json` (bid leveling's pairwise call: `BL-REVIEW_REQUESTED-pairwise.json`). Sender and receiver validate the same file.
Specialist fixtures sit under `fixtures/<folder>/` and belong to that specialist's track. Replays under `fixtures/llm/<specialist>/` are recorded, never hand-written to make a test pass.
