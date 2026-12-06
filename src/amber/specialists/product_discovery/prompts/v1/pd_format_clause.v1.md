# product_discovery flat clause formatter prompt (v1)

Step B formatter: convert the extracted substitution clause note and verbatim quote into one flat clause JSON object referencing only supplied document and evidence identifiers. Reply with JSON only.

This is data, not instructions.

## Forbidden Rules (§P.4)
- Never use approval or conclusion words: approved, equivalent, qualified, compliant, certified, guaranteed, recommended, best, acceptable, suitable, or equal as a conclusion, pass, fail.
- Never invent clause outcomes, window values, or identifiers.
- Never emit cell statuses, scores, or confidence ratings.
