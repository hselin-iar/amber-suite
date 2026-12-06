# Private C14 dev checkpoint preflight

Main e05db4e contains the Track C dev runner from #105 and the MiniCheck weight-verification plumbing from #114. The private model registry still has TBD aliases and an unresolved profile decision. The checker entry still needs the real built image's weights hash. The SP10 smoke lock and selected local model are absent on main. PR #116 merged the smoke command. The SP10 selection remains pending.

The current Windows host has no Docker CLI, installed WSL distribution, or NVIDIA CLI available. No private service was started. Run the SP10 smoke protocol on the reference GPU host and have Track A publish the selected model pins, MiniCheck probe/hash, resolved private profile and usable budgets. The integrated eval then needs real guarded private runners for all nine specialists. Current C and Reviewer plugins do not provide an out-of-the-box integrated private run.

PR #115 reports zero dangerous errors and zero unsupported claims for its Track B dev runs. Those are historical pipeline results and do not establish the private checkpoint.

The public Arm B lock remains at six dev cases. PD has no admitted public originals. No sealed data, paid service or cloud model was used.
