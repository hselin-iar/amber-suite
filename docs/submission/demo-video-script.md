# Demo video script (max 5:00) — Amber Specialist Suite

DRAFT. Written 6 Dec 2026 from `main`. Screens and clicks below use the routes that exist today; the UI pass on `feat/a-ui-intel` may rename or rearrange panels, so re-check each step against the final console before recording. Record at 1440x900, one take per segment, cut together. Read the narration, do not improvise numbers. **[HUMAN]** marks things a person must do or supply.

## Before recording (about 10 minutes)
```bash
# terminal 1: the richer demo API (recorded review run, cited PDF, reviewer challenge, held live run)
cd <repo> && make setup
uv run python -m tests.e2e.server --port 8766      # key: e2e-key
# terminal 2: console against it
cd ui && npm install && npm run build
AMBER_API_URL=http://127.0.0.1:8766 AMBER_API_KEY=e2e-key npm run start   # http://127.0.0.1:3000
```
- Plain toy-chain demo instead (no recorded review run): `make ui-api` and `make ui` (key `demo-key`), then `make ui-demo-run` prints a run URL; `SIZE=large` waits at the operator gate and ends `needs_human`.
- Close other windows, hide bookmarks, set the browser to 1440x900. Have the README open in a second tab.
- Do not show or speak any API key, home path or personal data.

## Timeline

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00 to 0:25 | Title slide, then README top | Show the deck's title slide, cut to the README architecture table | "Procurement teams lose days comparing bids, checking submittals and vetting vendors. Amber Specialist Suite is eight specialists Amber can call, each returning structured output with sources, a confidence, and a handoff to a person when it is not sure. Everything in this video is synthetic data." |
| 0:25 to 1:00 | Terminal | Run `make demo`; let the output scroll to the Small and Large plan lines | "Offline coordinator demo: a small plan runs one specialist, a large plan runs three with operator decisions at each handoff. Zero model calls, zero dollars: this is the orchestration and contract layer, deterministic." |
| 1:00 to 1:50 | Console `/` then the held live run | Open Mission control; start or open the live run; show the call plan and the painted timeline growing; pause and resume | "The console renders only what the coordinator recorded. Each line is a specialist; solid paint is finished work, chalk dashes are planned work. Every step, tool call and model call is an event I can pause, or replay." |
| 1:50 to 2:20 | Run page replay scrubber | Drag the scrubber back to an early event, then forward; open one event in the trace | "I can scrub to any moment and see exactly what the agents knew then. This is the audit trail, not a log file." |
| 2:20 to 3:10 | Run result -> a finding -> Evidence | Open a finding; click its citation; show the highlighted region on the cited page (the `table60.pdf` page in the e2e server) | "Every finding cites a document and page, and the verifier checks the cited region, not just the text. One click and I see the source with the exact region highlighted." |
| 3:10 to 3:45 | Needs you | Open the inbox; open the reviewer-challenged item; record an answer | "When a specialist is not sure, it does not guess. It raises an open item. Humans record decisions; no agent ever expresses an approval, and the interface does not have the word." |
| 3:45 to 4:25 | Egress & profile, Audit | Show the profile chip, empty allowlist, egress log and chain state (say "not served" where the screen says so); show README private-mode section | "Private mode has an empty endpoint allowlist and four independent egress layers: gateway, guarded transport, a socket guard inside Python, and a host firewall rule, with a hash-chained egress log. Reference box: RTX 4050 laptop, 6 GB, WSL2." |
| 4:25 to 4:50 | Scorecard, Compare | Show whatever is populated; for empty panels say what they are waiting for | "Measured numbers are produced by pre-registered evaluations. The GPU smoke run and the sealed evaluation are the remaining human gates, so we are not quoting accuracy or latency figures today." |
| 4:50 to 5:00 | Closing slide | Show repo link and contact **[HUMAN]** | "Clone, `make setup`, `make demo`: running in minutes. Thank you." |

## Rules for what you say
- Never claim accuracy, latency, cost per run, or cloud-versus-offline parity: none is measured yet (README "Measured Cost & Latency Disclosure"). "Zero model calls" is true for `make demo` and the hero chain test only.
- Say "synthetic" when a package or vendor name appears (`SYN-*`).
- If a panel says "not served yet", read it as it is; do not apologise or invent.
- Do not say a vendor is approved, qualified, awarded or accepted.

## Pre-flight checklist
- [ ] `make gates` green on the commit you record from
- [ ] Console loads with no request to a non-local host (browser network tab)
- [ ] Evidence page highlights the region (not just opens the PDF)
- [ ] Needs-you answer records and the item leaves the inbox
- [ ] Final cut is at most 5:00 **[HUMAN: upload and add the link to the submission form]**
