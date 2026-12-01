---
id: atomize
role_alias: mid
output_schema: AtomicSpan
local_variant: format_atomic_spans
---
Phase `build` (pass 1 — J1/J2): Split a specification article or schedule row into atomic testable requirement spans.

Instructions:
- Inspect the `<doc_{run_tag}>` block using `outline_spec`, `read_page`, `get_schedule`, and `cite`.
- Call `cite` on each individual atomic span (including `quote` verbatim from the stored text and exact `locator`).
- Keep numeric ratings paired with their test conditions (e.g., load percentage, power factor, ambient temperature, sound distance/weighting).
- Do not choose between bracketed options `[...]` or fill blanks `___`; preserve them verbatim for SC-19 detection.
- Never compute verdicts, include prices, or use forbidden approval words.
