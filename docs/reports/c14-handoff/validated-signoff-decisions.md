# Sign-off decisions for Sohan

Four unchanged configs passed the specialist loaders. The existing dev setup loads the policy profile and rulepack with separate roles. Example values below are source-backed candidates. Confirm them or record an alternative and basis.

## Product Discovery

- DOC3 Q-8 candidates for `near_miss_pct`, `stale_months`, `completeness_min_pct`, and `delivery_shorter_pct` are 2, 24, 80, and 30. Percent settings use a 0 to 100 scale. Staleness uses months.
- `fuzzy_band_low` / `fuzzy_maker_ratio` use fractions 0.80 / 0.92 (PD-V4). Choose the integer `budgets.tokens` cap.
- Q-8 also names reader escalation 20% and validity 30 days. Those settings are absent from the rulepack, so there are no values in these files to sign for them.

## Pre-qualification

- PQ-5 candidates are 0.10 absolute EMR and 0.10 relative TRIR and financial-ratio widths. A relative width of 0.10 means 10%. Choose the DART relative width and the PQ-7 tolerances in the compared quantities' units.
- Confirm whether a separate `emr.single_year_flag` value is needed. PQC-08 defines the flag by comparison with the profile's EMR flag maximum.
- Sign each of the eight duplicated band/tolerance keys once. DOC3 names the rulepack as the owner. Both files currently hold identical null entries.
- Select the unresolved profile values below. This includes the PQ-12 dollar limit, which DOC3 explicitly leaves unset.

- `insurance.gl_each_occurrence_usd` - choose value and basis
- `insurance.gl_aggregate_usd` - choose value and basis
- `insurance.umbrella_usd` - choose value and basis
- `insurance.el_each_accident_usd` - choose value and basis
- `insurance.require_ai_endorsement` - choose value and basis
- `bonding.single_multiple` - choose value and basis
- `bonding.aggregate_rule` - choose value and basis
- `bonding.letter_max_age_days` - choose value and basis
- `bonding.min_surety_rating` - choose value and basis
- `emr.band_met_max` - choose value and basis
- `emr.band_flag_max` - choose value and basis
- `emr.years_required` - choose value and basis
- `emr.explain_at` - choose value and basis
- `safety.benchmark_source` - choose value and basis
- `safety.trend_years` - choose value and basis
- `fin.current_ratio_min` - choose value and basis
- `fin.de_max` - choose value and basis
- `fin.statement_types` - choose value and basis
- `fin.max_age_months` - choose value and basis
- `experience.n_projects` - choose value and basis
- `experience.min_value_usd` - choose value and basis
- `licence.min_years_held` - choose value and basis
- `second_approver_limit_usd` - choose value and basis
- `restricted_templates_by_state` - choose value and basis

For `fin.statement_types`, the contract enum is audited, reviewed, compiled, internal, tax_return, unknown. Choose the eligible subset. Restricted-template lists use jurisdiction and CriterionTemplate codes.

### Criterion-builder mappings and sign-off status

The current builder copies the financial age in months into a days criterion and passes bonding profile values straight into USD criteria. A local candidate fix has passed focused tests. The mappings below describe that candidate and remain pending integration before sign-off.

- `fin.max_age_months` is a calendar-month window. The candidate builder subtracts the configured months from the UTC criteria-build date, clamps the cutoff day to the last day of its month if necessary, and stores the elapsed days in the criterion. For example, 12 months anchored on 2024-02-29 yields 366 days. The day count is anchored at build time.
- `bonding.single_multiple` is dimensionless. Multiply it by the package value in USD to obtain the single-project bonding threshold. For example, 1.0 times a $2,000,000 package yields a $2,000,000 threshold. If the package value is unavailable, leave the threshold unset and request the package value.
- `bonding.aggregate_rule` stays unset in the US profile per Sohan's decision. Use an explicit package-specific aggregate threshold in USD, including an explicit operator override when supplied. An absent package threshold remains unset.

The 12-month window and 1.0 multiplier are unsigned Sohan policy candidates. PQ-7 financial tolerance remains unset pending a signed value.

## Reviewer

Confirm the existing dev-tunable proposals and approve the rubric, severity map, worked examples and answer keys. Rate settings are fractions. Keep the documented large run cap at 80. The rubric still has an empty worked-examples list.

- `page_window` - 1
- `parallel.units` - 4
- `budget.tools_per_trial` - 4
- `budget.run_cap` - {"small": 10, "medium": 30, "large": 80}
- `checker_max_calls_per_target` - 3
- `repeat_agreement_floor` - 0.85
- `checker_repeat_floor` - 0.9
- `spot_check.rate` - 0.05
- `spot_check.disagreement_cap` - 0.1
- `spot_check.disagreement_min_labels` - 20
- `pairwise.trials_per_order` - 1
- `severity.reviewer_disagreement_rc19` - "blocking"
- `second_signal.max_span_tokens` - choose value and basis
- `injection.context_chars` - 40
- `injection.quote_chars` - 200
- `name.strong` - 0.92
- `name.possible` - 0.8
- `severity.map` - "existing severity table (enum validated)"

## Checked configs

- `config/rulepacks/product_discovery.yaml` - `a1460de6c08d2fef1f159c0fb3dae3f569fdaac7e01badee4e904a5cef1731b3`
- `config/rulepacks/prequal.yaml` - `94bbaa1c8cc1af1b85cac16c0b8ad3b47c460e22f338f56eea4ea5deeaac1e29`
- `config/prequal/policy_profiles/prequal_default_us.yaml` - `662c1a5d2919446ddc97c6614513e317c594b5aa3b983071c88093db5c809313`
- `config/rulepacks/reviewer.yaml` - `ac3903ce3151be657d1a62bd0ec446f0914d27bc4cb1bdce5e771464a84585e6`
