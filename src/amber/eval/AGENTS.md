# AGENTS — eval/ (harness and stats: Track A; scorers per track)

Sealed eval runs only after SP11 (every `no_public_default` value signed, pre-registration file hashed): `make eval-sealed`. Dev splits only before that (`make eval SPLIT=dev`).
`freeze_hashes.py` is Track A's; B11 and C14 call it, never copy it. Never change a protocol or threshold after seeing a result (record it as a new version). Scorers are per track: `eval/scorers/<folder>.py`.
Report gaps honestly (parity, abstentions, failed cases); a gap is a README entry, not something to hide.
