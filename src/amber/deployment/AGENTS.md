# AGENTS — deployment/ and deploy/ (Track A: Nilesh, Claude Code)

Steps A12 and A13 (`docs/DOC4/DOC4-trackA.md`); DOC3 file `docs/DOC3-specialists/DOC3-private_deployment.md` by `## §P.n` heading. Policy decisions live in Python here; `deploy/` scripts hold no policy. Nothing else imports `amber.deployment` internals; specialists add their own `config/egress_manifests/<id>.yaml`.
Never write "guaranteed", "approved", "secure", "compliant", "certified" or "air-gapped" in an enum, finding, disclosure or doc string.
Hardware: Nilesh develops on a MacBook. `make private-up` on macOS is DEV MODE (arm64 images, Metal llama.cpp, no host egress rule) and is never evidence. The smoke test, model pick, parity numbers and zero-egress proof run on Yash's GPU machine (the reference box); no model size is locked before the smoke run.
The host `DOCKER-USER` DROP rule is the Linux egress control; Docker Desktop does not support it (RT-10 `skipped`, the claim rests on the network-off run plus capture).
Unsigned values stay `basis: no_public_default` placeholders; Sohan fills the class registry, canaries and secret patterns.
