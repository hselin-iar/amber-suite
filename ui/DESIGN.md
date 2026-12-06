---
name: Amber Operator Console
description: Locate Marks. Each specialist runs as a painted locate line across one time scale, on a cool concrete page beside an asphalt rail.
colors:
  rail: "#1e2225"
  rail-2: "#2e3438"
  rail-ink: "#eef0ee"
  rail-ink-2: "#aeb5b4"
  page: "#dfe2e0"
  sheet: "#f3f4f2"
  sheet-2: "#e7e9e6"
  ink: "#1b1f21"
  ink-2: "#454c4f"
  ink-3: "#565d60"
  rule: "#c7cccb"
  rule-strong: "#8f9799"
  station: "#1b1f21"
  paint-blue: "#0067b1"
  paint-green: "#2e8540"
  paint-purple: "#7b3fa0"
  paint-orange: "#d95f14"
  paint-pink: "#cf2f69"
  paint-yellow: "#b88a00"
  chalk: "#ffffff"
  chalk-casing: "#a9b0b1"
  act: "#1b1f21"
  act-ink: "#ffffff"
  act-soft: "#d6dde3"
  link: "#08508a"
  ok: "#1f6230"
  ok-soft: "#d5e9d8"
  run: "#08508a"
  run-soft: "#d6e4f0"
  warn: "#6e4a00"
  warn-soft: "#f2e2b8"
  bad: "#9b1f17"
  bad-soft: "#f3d5d0"
  quiet: "#4d5558"
  quiet-soft: "#e0e4e3"
  attn: "#9b1f17"
typography:
  display:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 650
    lineHeight: 1.45
    letterSpacing: "-0.01em"
  headline:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 650
    lineHeight: 1.45
    letterSpacing: "-0.01em"
  title:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1rem"
    fontWeight: 650
    lineHeight: 1.45
    letterSpacing: "-0.01em"
  reading:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1.625rem"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.02em"
  body:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tnum"
  body-sm:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "0.04em"
  mono:
    fontFamily: "ui-monospace, SF Mono, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  sm: "2px"
  md: "4px"
  pill: "999px"
spacing:
  s-1: "4px"
  s-2: "8px"
  s-3: "12px"
  s-4: "16px"
  s-5: "24px"
  s-6: "32px"
components:
  button:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  button-hover:
    backgroundColor: "{colors.sheet-2}"
  button-primary:
    backgroundColor: "{colors.act}"
    textColor: "{colors.act-ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  button-danger:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.bad}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "6px 10px"
  chip-ok:
    backgroundColor: "{colors.ok-soft}"
    textColor: "{colors.ok}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.pill}"
    padding: "1px 8px 1px 6px"
  chip-run:
    backgroundColor: "{colors.run-soft}"
    textColor: "{colors.run}"
    rounded: "{rounded.pill}"
    padding: "1px 8px 1px 6px"
  chip-warn:
    backgroundColor: "{colors.warn-soft}"
    textColor: "{colors.warn}"
    rounded: "{rounded.pill}"
    padding: "1px 8px 1px 6px"
  chip-bad:
    backgroundColor: "{colors.bad-soft}"
    textColor: "{colors.bad}"
    rounded: "{rounded.pill}"
    padding: "1px 8px 1px 6px"
  chip-quiet:
    backgroundColor: "{colors.quiet-soft}"
    textColor: "{colors.quiet}"
    rounded: "{rounded.pill}"
    padding: "1px 8px 1px 6px"
  rail:
    backgroundColor: "{colors.rail}"
    textColor: "{colors.rail-ink}"
    width: "228px"
    padding: "16px 12px"
  rail-link-current:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "6px 8px"
  sheet:
    backgroundColor: "{colors.sheet}"
    rounded: "{rounded.md}"
  ledger-header:
    backgroundColor: "{colors.sheet-2}"
    textColor: "{colors.ink-2}"
    typography: "{typography.label}"
    padding: "8px 10px"
  timeline-lane:
    height: "84px"
  timeline-step:
    height: "11px"
    rounded: "6px"
---

# Design System: Amber Operator Console

## Overview

**Creative North Star: "Locate Marks"**

The console reads like a utility locate on a street: every specialist in a run is a painted line in its own locate colour, laid across one shared time scale, and work that has not happened yet is chalk. The page is cool poured concrete; the navigation rail and all ink are asphalt. The call plan is drawn as a transit-style line diagram, with stations per step, interchanges at handoffs, and connectors that turn only at 45 degrees. Below it, the locate timeline lets the paint grow along a moving "now" line as steps, tool calls and model calls stream in.

The density is that of an operator console: 14px body, tabular figures everywhere, 1px rules instead of boxes, and a ruled side column of readings rather than cards. Colour carries two independent vocabularies that never trade places. Locate paints identify who (a specialist lane). Status tones say how it went, and always arrive with an icon and a word. The world is light only, uses system faces only (the console runs offline), and is flat: depth comes from the asphalt-against-concrete contrast and from rules, not shadows.

Only the run page was recomposed in this world. The other routes (runs list, inbox, findings, trace and the rest) inherit these tokens through the shared stylesheet, but their components still carry earlier layouts; treat them as on-palette, not as exemplars of the Locate Marks composition.

**Key Characteristics:**
- Asphalt rail (228px) against a cool concrete page; asphalt ink for text and primary actions.
- Six locate paints, one per specialist lane, stable across runs.
- Chalk-white dashes on a grey casing for planned work; solid paint for done work.
- Status tones are a separate vocabulary: soft fill, dark text, icon plus word.
- 1px rules, 4px corners, no shadows on resting surfaces.
- Every mark on the timeline is a link to its recorded event in the trace.

## Colors

Asphalt and concrete neutrals carry the page; six saturated locate paints carry identity; status tones carry state.

### Primary
- **Asphalt Ink** (`ink`, `act`, `station`): body text, primary button fill, the run plan's connectors and station outlines, the timeline's top rule and now line, and the 1px id-column rule. One colour does all of this deliberately: the world's only "brand" is the asphalt.
- **Asphalt Rail** (`rail`, with `rail-2` for hover and dividers): the left navigation rail, painted full height of the page. Rail text is `rail-ink`; secondary rail text is `rail-ink-2`.

### Secondary
- **Locate Paints** (`paint-blue`, `paint-green`, `paint-purple`, `paint-orange`, `paint-pink`, `paint-yellow`): one per specialist lane. A lane sets `data-paint` and everything inside it (swatch, span, step segments, model swaths, tool flags, live station) reads that one paint. Each specialist has a preferred paint it keeps across runs (bid leveling blue, spec compliance green, schedule risk purple, lead time orange, product discovery yellow, vendor discovery pink); a clash inside one run takes the next free paint. Yellow is an ochre (#b88a00) so it holds on concrete.

### Tertiary
- **Chalk** (`chalk`, cased by `chalk-casing`): planned work only. A plan node with nothing recorded yet is a chalk dash line on a grey casing in the line plan, and a chalk dash track in the timeline lane. Chalk also fills station and interchange discs, which are planned-or-open stops until lit.
- **Survey Link Blue** (`link`): text links and every focus ring (2px outline). It is the only blue outside the paint set and the `run` tone.

### Status tones
- **Ok / Run / Warn / Bad / Quiet** (`ok`/`ok-soft`, `run`/`run-soft`, `warn`/`warn-soft`, `bad`/`bad-soft`, `quiet`/`quiet-soft`): status chips, notices, verifier check marks and gate markers. Always a soft fill with dark text of the same family, always beside an icon and a word.
- **Stale**: the warn pair plus a 135-degree hatch (2px stripe every 6px). Stale is never signalled by colour alone.
- **Attention** (`attn`): the rail's count badge only.

### Neutral
- **Poured Concrete** (`page`): the page ground. Cool, not beige.
- **Sheet** (`sheet`, `sheet-2`): ledger and form surfaces; `sheet-2` for table headers, footers, disabled controls and hover.
- **Ink 2 / Ink 3** (`ink-2`, `ink-3`): secondary text, labels, axis ticks, notes.
- **Rules** (`rule`, `rule-strong`): 1px hairlines between rows (`rule`) and under headers or section tops (`rule-strong`).

### Named Rules
**The Two Vocabularies Rule.** A lane paint is never a status colour, and a status tone is never a lane identity. A failing specialist keeps its paint; the failure shows as a status chip, a red diamond check, or a gate marker.

**The Chalk Rule.** Chalk means planned work only. Nothing recorded is ever drawn in chalk, and nothing planned is ever drawn in paint.

**The Icon And Word Rule.** Every status renders as icon plus word plus tone. Colour alone never carries a state; stale adds a hatch, skipped checks are hollow, failed checks are rotated diamonds.

## Typography

**Display Font:** system-ui (with -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial)
**Body Font:** the same system sans
**Label/Mono Font:** ui-monospace (with SF Mono, Menlo, Consolas), for ids only

**Character:** One plain system sans at a firm 650 weight for headings, set tight and small; the console speaks through structure and paint, not type. Mono appears only where a value is an identifier.

### Hierarchy
- **Display** (650, 1.5rem, tracking -0.01em): page title (the run id header).
- **Headline** (650, 1.25rem): page-level section headings.
- **Title** (650, 1rem): section heads above the line plan, timeline, findings and open items.
- **Reading** (700, 1.625rem, line-height 1.1, tracking -0.02em): the side column's recorded counters (events, steps, tool calls, model calls); the wide tokens reading drops to 1.25rem. Each reading is a link into the trace.
- **Body** (400, 0.875rem, line-height 1.45, tabular figures): all running text and table cells; paragraphs cap at 72ch.
- **Label** (600, 0.75rem, tracking 0.04 to 0.05em, uppercase): ledger column headers, the timeline axis label, side column section headings. These name the column or section they sit on; they are never a kicker above a heading.
- **Mono** (0.8125rem): run, result, finding and evidence ids; tool names in the plan.

### Named Rules
**The Mono Is For Ids Rule.** Monospace marks identifiers only. Numbers in prose and tables stay in the sans with tabular figures.

## Layout

A two-column shell: the 228px asphalt rail is sticky at full viewport height, and the page column takes the rest, padded 24px top and 32px sides and bottom, with 24px between blocks. Spacing steps are 4, 8, 12, 16, 24, 32px.

The run page stacks top to bottom: a header (mono id, status chip, size/mode/profile, live state with sequence number, actions) closed by a `rule-strong` hairline; the full-width line plan; then a split of the locate timeline (fluid) beside a 320px ruled side column of readings, budget, handoffs and recorded controls; findings and open items below.

The locate timeline is a grid of a 232px label column and a fluid track. Every lane shares one time scale and is 84px tall, divided by dashed `rule` hairlines. Positions are percentages of the run's elapsed time, so a segment's length equals its measured duration; a 4px minimum (10px for a lane span, 3px for a model swath) only keeps an instant visible.

The front door (`/`, Ask Amber) is a chat page: a centred column (`--ask-w`) holding the composer, then the thread. The handler's request sits right-aligned on a `sheet-2` block; Amber's response follows under a small ink "A" mark and is made of one turn per run. A turn is a grid of the response (fluid) beside a 248px ruled side column of readings, models, budget and profile, opened by a 1px `rule-strong` rule. Inside the response, top to bottom: the turn header (mono run id, status chip, live dot, size/mode/seq/elapsed), the line plan, the work log, "Needs you" (gate cards and open items), findings, the timeline with its replay scrubber, and the summary card once the run finished. With no thread open, the page shows the composer, suggested requests, the desk's thread history and the runs recorded on the API. Mission control moved to `/mission`.

Responsive: at 1100px the split collapses to one column. At 760px the rail becomes a wrapping top bar without its footer, page padding drops to 16px, each timeline lane's label moves above its track so the track keeps full width (tool name hidden), and findings rows restack into blocks with the id first. The line plan scrolls horizontally inside its frame rather than shrinking.

## Elevation & Depth

Flat. Resting surfaces carry no shadow; depth is the asphalt rail against the concrete page, then sheets on concrete separated by 1px rules. The single shadow token (`shadow-pop`) is reserved for transient popovers. Within the drawings, layering is literal: chalk sits on a grey casing, a live paint line sits on a 22%-opacity halo of itself, and model swaths are 32% washes of the lane paint hung under the step segments.

### Shadow Vocabulary
- **Pop** (`box-shadow: 0 6px 18px rgb(32 38 36 / 0.16), 0 1px 3px rgb(32 38 36 / 0.12)`): transient overlays only.

### Named Rules
**The Ruled Not Boxed Rule.** Sections sit on hairlines, not in cards. The side column is one ruled column; the timeline and line plan open on a 2px ink rule and close on a 1px `rule-strong` rule.

## Shapes

Square-ish: 4px corners on buttons, inputs, sheets and notices; 2px on swatches and check marks; full pills only for status chips and the rail count badge. Rules are 1px everywhere except the 2px ink rule that opens each drawing and the 2px now line. In the drawings, painted lines have round caps, step segments are 11px capsules, tool calls are pin flags (a 2px ink staff with a paint pennant), findings pins are 10px ink diamonds, gates are warn-outlined diamonds, and plan connectors turn only at 45 degrees.

The ledger's id column is booked behind a single 1px asphalt rule on its right edge (`station`), drawn as a background so it runs the full row height; on narrow screens it drops away as rows restack.

## Components

### Buttons
- **Shape:** gently squared (4px).
- **Default:** sheet fill, ink text, 1px `rule-strong` border, 600 weight, 6px 12px; hover moves to `sheet-2` with an `ink-3` border; active nudges down 1px.
- **Primary:** asphalt fill and border with white text.
- **Danger:** sheet fill with `bad` text and a pale red border.
- **Disabled / busy:** `sheet-2` fill, `ink-3` text, not-allowed cursor; busy drops to 75% opacity with a progress cursor.
- **Focus:** 2px `link` outline, 2px offset (global).

### Chips
- **Style:** pill, soft tone fill, dark tone text, 600 weight at 0.8125rem, a leading status icon, then the word.
- **Variants:** ok, run, warn, bad, quiet, and stale (warn pair plus hatch).

### Inputs / Fields
- **Style:** sheet fill, 1px `rule-strong` border, 4px corners, 6px 10px.
- **Focus:** 2px `link` outline flush to the field with an asphalt border.
- **Field label:** 0.8125rem `ink-2` above the control, 4px gap.

### Navigation
- **Rail:** asphalt, brand at top over a `rail-2` divider, links 6px 8px with 4px corners; hover `rail-2`; the current page is a concrete-sheet tab with ink text. Counts are mono pills in `attn`. Footer carries connection state and a keyboard hint.

### Ledger
- **Style:** sheet table; uppercase label headers on `sheet-2`, sticky; 7px 10px cells over `rule` hairlines; tabular numbers right-aligned; selected rows take `act-soft`.

### Line Plan (signature)
The call plan as a transit diagram on the concrete page. Each plan node is a line in its lane paint (10px, round caps); planned nodes are chalk dashes on a 9px grey casing; the live node carries a paint halo and a lit station with a pulsing ring. Steps are chalk stations outlined in ink with their names beneath; the live step is bold. Handoffs are 3px ink connectors between termini and interchanges, turning at 45 degrees; a handoff outside the plan is dashed. Each line ends with its status drawn as an icon-and-word chip. Lanes are focusable and selectable.

### Locate Timeline (signature)
One lane per plan node on one time scale. The label column holds a paint swatch, the node name, its tool and a status chip. In the track: the chalk plan track, the node's span, step segments (11px capsules in paint, a running step pulsing at its leading edge), model-call swaths hung beneath whose depth scales with tokens, tool-call pin flags, verifier checks (filled pass, hollow skip, red diamond fail), findings pins and gate diamonds. A 2px ink now line with a dark tag moves across all lanes. Every mark is a link to its recorded event in the trace and shows a 2px ink outline on hover or focus. A legend under the timeline keys each mark.

### Readings
The side column's counters: large 700-weight numbers above small `ink-2` names, two per row, the tokens reading spanning both. Each number links to the matching trace filter.

### Composer (Ask Amber)
One large autosizing textarea on a sheet opened by a 2px ink rule, focus drawn as the global 2px `link` outline. Above it, attached documents are mono-id chips with a detach button. The bar below holds "Attach from this package" (a popover picker, the one place `shadow-pop` appears, listing only documents the API serves), the route pill, a route select and a size select, and the primary Send button with a cmd+enter hint. The route pill carries the specialist's lane paint as a short swatch; a suite plan shows three stacked paint lines instead. A hint line always says that routing is a console stand-in (a keyword table, not a model) and states what blocks sending.

### Work Log
The recorded events of a run grouped by plan node, each node a collapsible block headed by its paint swatch, name, status chip and counts (steps, tools, models, verifier marks, findings) with measured duration. Rows hang off a 2px painted vertical line in the node's paint; each row is a chalk station on that line (a 2px-cornered ink diamond for a finding), then time, an icon and word for the kind, the event's own recorded text and verifier chips. Each row links to its step in the trace. Long nodes show the latest 14 rows behind a "Show N earlier events" control. Rows settle in with the standard ease; under reduced motion they appear.

### Gate Cards
A held handoff is a 4px-cornered sheet card with a 1px `rule-strong` border: heading in words ("Handoff waiting for you", "Handoff released", "Handoff denied"), status chip, mono handoff id, the coordinator's question, and Release / Deny buttons while undecided. After a decision the buttons go and the card states what the coordinator recorded. When every gate of the run is decided a run-soft strip offers "Continue the run" and says it re-calls the same request id.

### Motion
New paint sprays in left to right (`clip-path` reveal, 700ms on plan lines, 560ms on steps and swaths); flags, checks and pins settle down 5px from 35% opacity (420ms); live stations and the live dot ring outward and fade. The now line glides linearly over 240ms. All use `cubic-bezier(0.16, 1, 0.3, 1)`. Under reduced motion every mark simply appears and the now line jumps.

## Do's and Don'ts

### Do:
- **Do** give each specialist lane exactly one locate paint via `data-paint`, and keep the specialist's preferred paint across runs.
- **Do** draw planned, unrecorded work in chalk on its grey casing, and switch to solid paint only when an event records it.
- **Do** size every timeline segment by its measured duration on the shared scale, and model swaths by recorded tokens; never by estimate.
- **Do** make every timeline mark and every side-column reading a link to its event or filter in the trace.
- **Do** pair every status with its icon and word; hatch stale; use shape (hollow, diamond) for check outcomes.
- **Do** separate sections with 1px rules and keep resting surfaces flat.
- **Do** keep the id column booked behind a 1px asphalt rule.

### Don't:
- **Don't** use a lane paint to mean a status, or a status tone to mark a lane.
- **Don't** use chalk for anything recorded, or for decoration.
- **Don't** compress, pad or round a segment's length away from its measured duration beyond the minimum visible width.
- **Don't** set ids, counts or prose in anything but the system faces; mono is for ids only.
- **Don't** show text in a response that the backend did not record: the summary card carries only the coordinator's recorded summary, and the router's pick is labelled as the console stand-in.
- **Don't** use a dark neon mission-control canvas or a grid of grey cards for run views.
- **Don't** bring back a coloured double rule on the id column; it is a single 1px asphalt rule.
