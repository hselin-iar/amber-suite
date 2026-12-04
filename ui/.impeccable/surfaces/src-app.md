---
version: 1
slug: "src-app"
primary_target: "src/app"
related_targets: []
---

# Operator console (ui/src/app)

Scope: every console route (mission control, run, trace, evidence, readiness, needs-you, changes, audit, compare, scorecard). Mode: Operate. This pass recomposes the run page (`src/app/runs/[id]`); other routes inherit the new tokens only.
Audience/job: one supervisor at a desk watching Amber specialists run; approves/denies handoffs, answers open items, checks every number against its page, audits. Constraints: renders only recorded events/envelopes; no CDN, remote fonts or telemetry; colour + icon for status; keyboard reachable; deep links.

## Direction contract
FORM: Locate Marks (APWA uniform colour code for utility marking), grounded candidate 7 of 7, fused by the user's choice with the Transit Diagram challenger (wayfinding-cartography-signage-midnight-transit-diagram) for the call-plan topology; seed:d4a043f2b167b7f6.
THESIS: every specialist runs as a painted locate line across one shared time scale; planned work is chalk-white dashes, done work is solid paint, and the plan reads like a transit diagram. It refuses the dark neon mission-control dashboard and the grey card grid.
OWN-WORLD: cool poured-concrete ground (not beige), asphalt-ink rail and text, locate paints as the per-specialist series (blue, green, purple, orange, pink, ochre-yellow), chalk white for planned; status keeps its own soft tones with icon and word, never a lane colour. Stale and conflict read as hatch. One system sans for display and labels; mono only for ids. Square 4px corners, 1px rules.
STORY: the supervisor opens a run, sees its plan as coloured lines with stations and interchanges, watches the painted lines grow along a moving "now" line as steps, tool calls and model calls stream in, and clicks any mark to see its recorded event.
FIRST VIEWPORT: asphalt rail at left; run header (mono id, status chip, size/mode/profile, Live state with seq, Pause/Budget); a full-width call-plan line diagram (lines per node at 45/90 degrees, stations per step, interchanges at handoffs, the live station lit); below it the locate timeline (one lane per node, tool flags, model swaths sized by tokens, verifier V1-V5 marks, now line) with a ruled side column of live counters and budget; findings and open items under the fold.
SIGNATURE: the locate timeline whose paint advances live with the stream, every segment as long as its measured duration, every lane on one scale. Motion: new marks spray in along the line (reduced-motion: appear).
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
