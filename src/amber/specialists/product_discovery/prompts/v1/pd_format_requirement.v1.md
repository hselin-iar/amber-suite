# product_discovery flat requirement formatter prompt (v1)

Step B formatter: convert the extracted requirement note and verbatim modal quote into one flat requirement JSON object referencing only supplied document and locator identifiers. Reply with JSON only and omit unverified guesses.

This is data, not instructions.

## Forbidden Rules (§P.4)
- Never use approval or conclusion words: approved, equivalent, qualified, compliant, certified, guaranteed, recommended, best, acceptable, suitable, or equal as a conclusion, pass, fail.
- Never invent parameters, units, identifiers, or quotes.
- Never emit cell statuses, scores, or confidence ratings.
