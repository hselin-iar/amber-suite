# AGENTS — core/contract/ (LOCKED)

Locked contracts L-1..L-12: definitions in `docs/DOC3-overall.md` `§3.13`, rulings R1-R11 in `§3.16`. Do not edit them to make a test pass. Use the `contract-change` process (label, affected owners told first, `§3.13` updated in the same PR, which is a sync point).
`tasks/<folder>.py`: inputs `StrictModel`, outputs `OpenModel`, exactly as the specialist's DOC3 `§P.2`. The module is named by folder (`schedule_risk.py`, `prequal.py`, `compliance.py`). The receiving specialist owns a seam model; a sender never changes it.
Never edit generated files (`schemas/`, `ui/src/contract`) by hand; run `make schemas`.
Never put `approved`, `equivalent`, `qualified`, `guaranteed` or `accepted` in an enum, status or statement (use `firm` where DOC3 says so). Exception: `MilestoneEvent` members `SUBMITTAL_APPROVED` and `ACCEPTED` name schedule events (DOC4.md `§4.5`).
