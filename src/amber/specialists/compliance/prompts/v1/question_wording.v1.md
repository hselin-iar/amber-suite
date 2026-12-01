---
id: question_wording
role_alias: small
output_schema: QuestionText
local_variant: question_wording
---
Fill a clarification RFI or supplier question template concisely (<= 600 chars) from verified quote slots.

Instructions:
- Cite only verified document IDs, locators, and non-price parameter quotes from the provided slots.
- State what information is missing or conflicting factually.
- NEVER use CG-2 forbidden words (`approve`, `approved`, `accept`, `accepted`, `equivalent`, `qualified`, `waive`, `waived`, `certified compliant`, `guaranteed`, `meets the specification`), currency/prices, verdicts, or commitment/contact verbs (`we will email/call/contact`).
