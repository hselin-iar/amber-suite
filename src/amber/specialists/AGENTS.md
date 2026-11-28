# AGENTS — specialists/ (all nine specialist folders)

Owners: Track B `bid_leveling`, `compliance`, `schedule_risk`; Track C `lead_time`, `product_discovery`, `vendor_discovery`, `prequal`; Track A `reviewer`. The private-deployment specialist is not here: it lives in `src/amber/deployment/`.
Open the folder's own AGENTS.md before the first edit. A specialist folder with no AGENTS.md in your copy belongs to another track (trimmed copy, DOC4.md `§4.7`): do not edit it. Never edit another track's specialist folder; ask its owner or open a sync or contract PR.
`BaseSpecialist` is in `core/specialist.py` (Track A). If a hook is missing for what you need, that is a contract-change PR (DOC3-overall `§3.13`), not a workaround.
Handoffs: depth 1 only, `same_run` or `follow_up`; the sender restates and validates against the receiver's model. Fixtures: `fixtures/seams/<handoff-id>.json`, both sides run the same fixture.
