---
name: Amber Operator Console
description: A surveyor's level book at a desk, for one supervisor watching Amber specialists run.
colors:
  rail: "#47321f"
  rail-2: "#5a4129"
  rail-ink: "#f4ead6"
  rail-ink-2: "#d9c6a3"
  page: "#f3f6f1"
  sheet: "#fbfcfa"
  sheet-2: "#e8eee6"
  ink: "#202624"
  ink-2: "#4a5652"
  ink-3: "#66726e"
  rule: "#c5d6da"
  rule-strong: "#93b0b8"
  station: "#c2412a"
  act: "#1c5870"
  act-ink: "#ffffff"
  act-soft: "#dcebf0"
  ok: "#2c6a3a"
  ok-soft: "#dcefdf"
  warn: "#7f5300"
  warn-soft: "#f5e7c6"
  bad: "#a4251c"
  bad-soft: "#f6dcd8"
  quiet: "#55615d"
  quiet-soft: "#e4e9e3"
typography:
  headline:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 650
    letterSpacing: "-0.01em"
  title:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "1rem"
    fontWeight: 650
    letterSpacing: "-0.01em"
  body:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tnum"
  label:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    letterSpacing: "0.04em"
  mono:
    fontFamily: "ui-monospace, SF Mono, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.8125rem"
rounded:
  sm: "3px"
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
    rounded: "{rounded.md}"
    padding: "6px 12px"
  button-hover:
    backgroundColor: "{colors.sheet-2}"
  button-primary:
    backgroundColor: "{colors.act}"
    textColor: "{colors.act-ink}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  button-disabled:
    backgroundColor: "{colors.sheet-2}"
    textColor: "{colors.ink-3}"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "6px 10px"
  chip-ok:
    backgroundColor: "{colors.ok-soft}"
    textColor: "{colors.ok}"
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
  rail-link-active:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "6px 8px"
  ledger-header:
    backgroundColor: "{colors.sheet-2}"
    textColor: "{colors.ink-2}"
    typography: "{typography.label}"
    padding: "8px 10px"
---

# Design System: Amber Operator Console

## Overview

**Creative North Star: "The Level Book"**

The console is a surveyor's field book open on a desk: a tan-brown cover rail on the left, a pale ruled page to the right, graphite ink, survey-blue ruling hairlines and one vermilion station rule. Every reading is booked against its station (an id) and closes on its source (a link to evidence or provenance). The supervisor reads a lot for a long time, so the page is dense, calm and ruled, not boxed.

The world is held to palette, ruling, density and the station rule. It never drifts into costume: no handwriting faces, paper textures or skeuomorphic stitching. It refuses the dark neon "mission control" dashboard and grey card grids.

Everything renders offline on a private box: system font stacks only, no remote fonts, no CDN.

**Key Characteristics:**
- Fixed cover rail (228px) plus a ruled page; content in ledgers and one ruled side column.
- Vermilion double rule behind every id column.
- Status is always icon + word + tone, never colour alone.
- Flat: hairlines carry structure; one shadow exists, for the floating command palette.
- Tabular numerals everywhere; mono only for ids, payloads and quotes.

## Colors

Warm cover, cool ruled page, one hot rule.

### Primary
- **Survey Blue Ink** (act): links, primary buttons, focus rings, selected rows (act-soft), budget bars. The only interactive colour.

### Secondary
- **Vermilion Station** (station): the double station rule beside id columns, the Needs-you count on the rail, and the active evidence bbox. Nothing else.

### Neutral
- **Field-Book Cover** (rail, rail-2) with **Cover Cream** text (rail-ink, rail-ink-2): the left rail only.
- **Ruled Page** (page): the app ground. **Sheet** (sheet) and **Sheet Shade** (sheet-2): ledger bodies and their headers, footers, payload wells.
- **Graphite** (ink, ink-2, ink-3): text in three strengths; ink-3 is for notes, placeholders and disabled text.
- **Survey Ruling** (rule, rule-strong): every hairline. rule between rows, rule-strong under headers, at section tops and on control borders.

### Status tones
ok, warn, bad, quiet, each with a soft background; run reuses act. Stale is warn plus a 135-degree hatch, never a new colour.

### Named Rules
**The One Vermilion Rule.** Vermilion marks stations and what needs the supervisor now. It is never a button, a heading, a border on a box, or decoration.

**The Icon-And-Word Rule.** No status, tone or state is conveyed by colour alone. A chip carries a lucide icon (13px) and a word; stale adds a hatch.

## Typography

**Body Font:** system-ui (with -apple-system, Segoe UI, Roboto, Helvetica Neue, Arial)
**Mono Font:** ui-monospace (with SF Mono, Menlo, Consolas)

**Character:** The operating system's own face, set dense and numeric. It reads as instrument, not brand.

### Hierarchy
- **Headline** (650, 1.5rem): page h1 in the page head. h2 is 1.25rem; section h2 drops to 1rem.
- **Title** (650, 1rem): section heads, run-graph node titles (0.875rem).
- **Body** (400, 0.875rem, 1.45): ledgers, forms, prose; paragraphs cap at 72ch. Secondary text is 0.8125rem.
- **Label** (600, 0.75rem, 0.04em, uppercase): ledger and trace column headers, side-column section heads (0.8125rem, 0.05em), palette group headings.
- **Mono** (0.8125rem): station ids, payloads, quotes, kbd hints.

### Named Rules
**The System Face Rule.** Only the system sans and system mono stacks. No webfonts, no next/font, no remote font requests.

**The Tabular Rule.** `font-variant-numeric: tabular-nums` is set on body; numbers in ledgers right-align.

## Layout

A two-column shell: a sticky 228px rail and a page column padded 24px top, 32px sides. Work pages split into a fluid main column and a 320px side column (24px gap). Spacing runs on a 4px base (4, 8, 12, 16, 24, 32). Ledger cells pad 7-8px by 10px. Below 1100px the side column drops under the main; below 760px the rail becomes a wrapping top bar and its footer hides.

## Elevation & Depth

Flat. Depth comes from tone (page, sheet, sheet-2) and hairlines (rule, rule-strong), not shadow. One overlay shadow exists, for the command palette. Run-graph nodes carry a faint 1px lift so they read as movable on the canvas.

### Shadow Vocabulary
- **Pop** (`box-shadow: 0 6px 18px rgb(32 38 36 / 0.16), 0 1px 3px rgb(32 38 36 / 0.12)`): command palette only.
- **Node** (`box-shadow: 0 1px 2px rgb(32 38 36 / 0.08)`): run-graph nodes only.

## Shapes

Nearly square. Controls, sheets and ledgers use a 4px radius; small wells and kbd use 3px; chips and the rail count are pills. Ruling is 1px; dashed rules mark inset forms, ghost (planned) graph nodes and unverified bboxes.

## Components

### Buttons
- **Shape:** gently squared (4px), 1px rule-strong border, 600 weight, icon + label with 6px gap.
- **Default:** sheet ground, ink text. **Hover:** sheet-2, border to ink-3. **Active:** 1px press down.
- **Primary:** act ground and border, white text. **Danger:** bad text, pale red border, no fill.
- **Disabled:** solid muted, never translucent: sheet-2 ground, ink-3 text, rule border, not-allowed cursor.
- **Busy:** progress cursor, 0.75 opacity.

### Unserved commands
A command the backend does not serve yet is not a disabled button. It is a muted text line (0.75rem, ink-3) with the command's icon and the reason.

### Chips
Pill, 0.8125rem 600, soft tone ground with tone text, icon first. Tones: ok, run, warn, bad, quiet, stale (hatched).

### Ledgers
Full-width collapsed tables on sheet. Uppercase label headers on sheet-2, sticky, ruled rule-strong below; rows ruled rule; hover tint; selected rows act-soft. The first column is the station column (see below). Totals in a sheet-2 footer.

### Station Rule (signature)
Every ledger (runs, trace, findings, open items, audit) books its id in a mono station column behind a double vermilion rule: two 1px lines, 3px apart, at the column's right edge. Readings sit to the right; each value carries a closure link to its evidence or provenance.

### Side column
One ruled column, no cards: each section sits on a rule-strong top hairline with an uppercase label head. Budget bars show what is left against the cap (6px track, act fill).

### Inputs / Fields
Sheet ground, 1px rule-strong, 4px radius, 6px by 10px. Focus: 2px act outline, border to act. Labels above in 0.8125rem ink-2.

### Navigation
Cover rail in rail brown with cream text. Links pad 6px by 8px; hover rail-2; the current page is a cut-out of the sheet (sheet ground, ink text). Counts sit right in a vermilion pill.

### Notices
Neutral notices are ruled top and bottom, no box. Only bad and warn notices get a soft tone box with a tinted border.

## Do's and Don'ts

### Do:
- **Do** book every id in a station column behind the double vermilion rule.
- **Do** pair every status colour with an icon and a word.
- **Do** keep the side column as ruled sections on hairlines.
- **Do** render disabled controls solid and muted (sheet-2, ink-3).
- **Do** show unserved commands as a muted text line with the reason.
- **Do** use only the system font stacks and local assets.

### Don't:
- **Don't** load remote fonts or anything from a CDN; the console runs with the network off.
- **Don't** use cards or boxed tiles as structure; no grey card grids.
- **Don't** use vermilion beyond the station rule, the rail count and the active bbox.
- **Don't** fade disabled controls with opacity.
- **Don't** drift into field-book costume: no handwriting, paper texture or stitching.
- **Don't** go dark-neon "mission control".
