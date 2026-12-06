# Vendor pre-qualification

## C14 dev baseline

On 2026-12-06, the C10 synthetic dev runner evaluated 30 cases with
3 pipeline repeats per case (A0) on Windows and Python 3.12. The runner
came from [C10 PR #53](https://github.com/hselin-iar/amber-suite/pull/53) at
`6f7901c0476229fbb9a95b29b9255983add57c37`. Timings use a monotonic clock around each
case runner, including its temporary SQLite store and document preparation.

| Metric | Dev result |
| --- | ---: |
| Case runs | 90 |
| Case-run latency p50 / p95 | 565 / 2574 ms |
| Model tokens and cost | Unavailable from the dev runner |
| Cases correct on all repeats | 2/30 |
| Abstained runs | 90 |
| Blocked or errored runs | 0 |
| Unsupported claims / claims scored | 0/0 |
| Dangerous errors | 24 |

All 24 dangerous-error counts came from missing expected findings.

The final dev checkpoint still needs a run on the integrated build with the required
inputs and model telemetry. This synthetic baseline has no sealed-eval results.

Run `EVAL-dev-A0-2d83c4c26ce0`, case-set hash
`sha256:b28fb0b93936ff89c736ca7def17b78ffd92eb5884e0a427d6b30a563a4b044e`.
