# START HERE (one-time; safe to delete once all three tracks have started)

This kit is laid out exactly as it sits at the repo root. Do not rename or move files.

## 1. Put it in the repo (Nilesh, once)
1. Create the empty repo `amber-suite`, unzip `amber-repo-kit.zip` at its root (`unzip amber-repo-kit.zip -d .`), then `git add -A && git commit -m "chore: add docs, rule files and kickoff kit"` and push `main`.
2. Tell Yash and Arya the repo URL.

## 2. Trim your own copy (each person, once per clone and per worktree)
`scripts/trim-docs.sh nilesh` | `scripts/trim-docs.sh yash` | `scripts/trim-docs.sh arya`
It deletes the docs and directory rule files that belong to other tracks, locally only (git does not see it). The exact lists are in `docs/DOC4/DOC4.md` section 4.7 and repeated here:

| Who | Deletes locally |
|-----|-----------------|
| Nilesh (Track A) | DOC2 specialist docs: bid_leveling, lead_time_prediction, product_discovery, schedule_delivery_risk, spec_submittal_compliance, vendor_prequalification, vendor_subcontractor_discovery; no DOC3 doc; no track file; no rule file |
| Yash (Track B) | DOC2 specialist docs: lead_time_prediction, private_deployment, product_discovery, reviewer_challenger, vendor_prequalification, vendor_subcontractor_discovery; no DOC3 doc; track files: DOC4-trackC.md; rule files (with their CLAUDE.md) in: `src/amber/core/fetch/`, `src/amber/specialists/lead_time/`, `src/amber/specialists/prequal/`, `src/amber/specialists/product_discovery/`, `src/amber/specialists/vendor_discovery/` |
| Arya (Track C) | DOC2 specialist docs: bid_leveling, private_deployment, reviewer_challenger, schedule_delivery_risk, spec_submittal_compliance; DOC3 specialist docs: schedule_delivery_risk, reviewer_challenger; track files: DOC4-trackA.md, DOC4-trackB.md; rule files (with their CLAUDE.md) in: `src/amber/deployment/`, `src/amber/specialists/bid_leveling/`, `src/amber/specialists/compliance/`, `src/amber/specialists/reviewer/`, `src/amber/specialists/schedule_risk/` |

## 3. Start the coding agent
Yash first sends Nilesh his GPU model, VRAM, RAM and OS (open item, DOC4.md section 4.5). Then paste your paragraph below into the agent from the repo root. Each agent reads `AGENTS.md` first, then one step only.

**A: Nilesh, Claude Code**

You are Track A (Nilesh) on the Amber Specialist Suite, working with Claude Code. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says A1, Repo scaffold and CI gates. Open `docs/DOC4/DOC4-trackA.md`, find the A1 block with `grep -n "^## A1 "` and read to the next `^## `, then read only the DOC3-overall sections that block's Reference line names, by heading. The kit has already put every doc and rule file in place and committed; build the scaffold around them. Work in your own worktree on branch `feat/a-a1` (`git worktree add ../amber-a-a1 feat/a-a1`), plan first, write the failing gate check first, then implement. Do not load other steps, whole DOC3 files, `vibe-antipatterns.md` or `prompt-patterns.md` unless a trigger in AGENTS.md says so. Finish with the Evidence block (diff limited to the step's targets, `make gates` output, the three planted-violation failures, one line on why it meets done-when), update your Session State row, and stop.

**B: Yash, Claude Code**

You are Track B (Yash) on the Amber Specialist Suite, working with Claude Code. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says B1, Compliance contract and pure layers. Open `docs/DOC4/DOC4-trackB.md`, find the B1 block with `grep -n "^## B1 "` and read to the next `^## `, then read only the DOC3 sections its Reference line names (`docs/DOC3-specialists/DOC3-spec_submittal_compliance.md` by `## §P.n` heading, never the whole file) and open `src/amber/specialists/compliance/AGENTS.md` before your first edit there. Do not wait for Track A's contract (SP1): use the local stand-ins the step's STUB/MOCK line describes, each marked `# TODO(SP1)`. Work in your own worktree on branch `feat/b-b1` (`git worktree add ../amber-b-b1 feat/b-b1`), write the named failing test first, then the code. Touch only the step's folder targets; anything outside your track's ownership is a stop-and-ask. Finish with the Evidence block (diff limited to targets, test output, one line on why it meets done-when), update your Session State row, and stop.

**C: Arya, Codex**

You are Track C (Arya) on the Amber Specialist Suite, working with Codex. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says C1, `core/fetch` and source policy. Open `docs/DOC4/DOC4-trackC.md`, find the C1 block with `grep -n "^## C1 "` and read to the next `^## `, then read only the DOC3 sections its Reference line names, by `## §P.n` heading, never a whole file. Codex does not load nested rule files from the repo root, so open `src/amber/core/fetch/AGENTS.md` yourself before your first edit. Work in your own worktree on branch `feat/c-c1` (`git worktree add ../amber-c-c1 feat/c-c1`). There is no plan mode, so state your plan in five lines, then write the named failing test first and implement. Do not wait for Track A: use the stand-ins the step's STUB/MOCK line describes, each marked `# TODO(SP1)`. Touch only the step's targets. Finish with the Evidence block (diff limited to targets, test output, one line on why it meets done-when), update your Session State row, and stop.

## 4. What is in the kit
- Root: `AGENTS.md` (the one rule file), `CLAUDE.md` (imports it), `scripts/trim-docs.sh`, this file.
- Nested rule files: `AGENTS.md` plus a one-line `CLAUDE.md` in `src/amber/{core,core/contract,core/fetch,deployment,eval,specialists}`, each specialist folder, `ui/`, `config/`, `fixtures/`.
- `docs/`: `DOC1.md`, `DOC2-overall.md`, `DOC2-specialists/` (9), `DOC3-overall.md` (v1.1), `DOC3-specialists/` (9), `DOC4/` (`DOC4.md`, `DOC4-trackA.md`, `DOC4-trackB.md`, `DOC4-trackC.md`, `vibe-antipatterns.md`, `prompt-patterns.md`).
- Your product `README.md` (feature F16) is built in step A14; this file is not it.

## 5. Left out on purpose (still in the project folder)
`DOC3-crosscheck-report.md` (cross-check scaffolding; its findings are folded into DOC3 and `DOC3-overall` section 3.16), `R1-R4` research notes and `Kaya_Track03_research-2.zip` (inputs used to write DOC2), `Kaya_Track03_DOC2_set.zip` (old bundle; its contents are in `docs/`), and `repo-rules/README.md` (staging note replaced by this file).
