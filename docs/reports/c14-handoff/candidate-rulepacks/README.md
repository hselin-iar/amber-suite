# Candidate sign-off package

These four YAML files are staged for review. Do not substitute them for active rulepacks until the required signatures and dev confirmation are recorded.

- PD values 2 / 24 / 80 / 30 and the 0.80 / 0.92 bands come from DOC3. The 16,000-token cap is Sohan's operational candidate. The saved PD pipeline baseline has 60 rows with no ctx_tokens measurements. The PD rulepack key currently has no runtime reader; this package does not enforce a cap. Reader escalation and validity settings in DOC3 Q-8 remain outside this package.
- PQ-5 EMR, TRIR and ratio widths use the documented examples. DART and the three selected PQ-7 tolerances are Sohan candidates. All eight shared entries match, including the unsigned PQ-7 financial tolerance.
- Sohan confirmed on 2026-12-06 that aggregate bonding stays unset and uses an explicit package threshold, and that PQ-7 financial tolerance stays unset pending a signed value. DOC3 PQC-08 uses the profile EMR flag maximum for the single-year comparison. The independent single-year setting remains unset. Virginia private EMR restrictions stay in the existing jurisdiction profile under CR-prequal-06. The US profile adds no state restrictions.
- Single bonding turns a profile multiplier into USD using the package value. Financial age becomes a calendar-month cutoff expressed in days at criteria freeze. Existing explicit package and operator thresholds keep their units. Aggregate profile values remain inactive until a distinct aggregate rule is specified.
- Reviewer proposals and severity map are unchanged. The 256-token span candidate does not enable the second signal. Sohan approved the rubric content and worked examples on 2026-12-06. The required dev confirmation remains open.
- Record the final PQ and Vendor Discovery Q-5 signatures and the required Product Discovery co-signature. Preserve dev confirmation before SP11 sealing. No signature or dev evaluation is recorded here.
