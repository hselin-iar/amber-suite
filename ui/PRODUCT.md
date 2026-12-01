# Product

<!-- impeccable:product-schema 1 -->

Inferred from the repository brief (DOC1 F14, DOC2-overall §2.14, DOC3-overall §3.11, DOC4 A11); no interview was possible in the build session. Facts marked (inferred) need the owner's confirmation.

## Platform

web

## Users

One supervisor at a desk who watches the Amber specialists (bid leveling, compliance, schedule risk, lead time, discovery, prequal, reviewer) work on a construction package. They watch runs live, approve or deny handoffs, answer the open items the specialists raise, check every number against its source page, and audit what ran where. Secondary: a colleague who receives a deep link to one finding.

## Product Purpose

The operator console is the human control plane of the Amber Specialist Suite. Success: the supervisor sees every agent step within a second of it happening, can open any finding's cited region in one click, and every control they use is recorded as an attributable event.

## Positioning

The console renders only what the backend recorded: run events, envelopes and evidence. It computes no domain value and never expresses an approval; humans record decisions, agents never do.

## Operating Context

Long supervision sessions on a desktop monitor, often with several runs going. Runs on localhost or a private box with the network off (private deployment profile). Data is synthetic in development (`SYN-` names) and client data in use; prices are gated by role.

## Capabilities and Constraints

- Next.js App Router, TypeScript strict; libraries locked by CR-overall-34.
- No CDN, no remote fonts, no telemetry; every request goes to the local host.
- Status by colour plus icon, never colour alone; WCAG AA; keyboard navigation for queues and the trace.
- Every screen deep-linkable; a run graph of 40 nodes and a trace of 500 steps stay responsive.
- Vocabulary bans: approved, equivalent, qualified, guaranteed, awarded, accepted never appear as a status or statement.

## Evidence on Hand

Recorded event fixtures (`fixtures/events/`), the toy coordinator chain (`make demo`), synthetic PDFs (`fixtures/ingest/`). No real client documents; nothing may be invented as a real vendor or product.

## Product Principles

1. Evidence is never more than one click away.
2. Show what was recorded; never infer state the backend did not emit.
3. Control goes through the coordinator's gates and is audited.
4. Calm density: the supervisor reads a lot, for a long time.
