# SAM Public V2 exclusions snapshot integration

Snapshot ID `SAM-EXCLUSIONS-PUBLIC-V2-26339` was registered with `SnapshotRepo` in
the local workspace database at `E:/amber-suite/data/amber.db`. The five capture
files are in `E:/amber-suite/data/snapshots/sam-exclusions-public-v2-26339`.
The data directory is Git-ignored. Copy or mount these files inside the target
service's `AMBER_SNAPSHOTS_DIR` and register them against that service's
`AMBER_DB_URL` if it uses a different database. Compose mounts the host
`AMBER_HOME/snapshots` read-only at `/var/amber/snapshots`.

The registration script takes an independently recorded SHA-256 of
`capture-provenance.json`, checks its four declared artifacts, and validates the
normalized capture and verifier manifest before adding the store entry. Repeating
the same registration is safe. Reusing the ID with different metadata is refused.

```sh
uv run python scripts/register_sam_capture.py \
  --snapshots-dir "$AMBER_SNAPSHOTS_DIR" \
  --capture-dir "$AMBER_SNAPSHOTS_DIR/sam-exclusions-public-v2-26339" \
  --db-url "$AMBER_DB_URL" \
  --provenance-sha256 504639c650acc52ec33df4a5f1932914dd9af919b5e872af09de503fdfae05df
```

## Scope and provenance

| Rows | Count |
| --- | ---: |
| Original CSV records | 169,149 |
| Missing or invalid UEI | 121,461 |
| Missing required date or SAM record number after the UEI filter | 4,562 |
| Date window excluded the publication date | 4 |
| Retained affirmative observations | 43,122 |

The original CSV has 31 columns and remains byte-identical to the ZIP member.
The adapter requires valid UEIs, source record identifiers and applicable date
windows. The capture includes 39,883 indefinite terminations whose observation
window ends on the publication date. The source-record index preserves `Indefinite`
and each original active date and SAM number. The capture includes legal names
for firms only. Other retained classifications can match by exact UEI. It contains
zero no-match records and gives no coverage guarantee for omitted or absent UEIs.

The publication date **2026-12-05** is inferred from GSA's documented YYDDD
filename convention and corroborated by the ZIP member date. The ZIP member
timestamp has no stored time zone and does not establish the publisher's release
time. The observed local ZIP write time **2026-12-06T09:35:06.4613185Z** is a proxy
for download completion. The actual HTTP completion time was not recorded.
`capture-provenance.json` separately records preparation time and file hashes.
[GSA extract calendar](https://open.gsa.gov/api/sam-entity-extracts-api/)

- Original ZIP SHA-256 `3572950a0c75c9c804f457ad520fc1da13eff8ae7ea073a09ba33c101ca5f2b8`
- Original CSV SHA-256 `2aa3a7035e8c028dbad7018ba85db90b7fc44b35877db3db091d14faf5caf41a`
- Normalized capture SHA-256 `8cfcf1ab95db6e89a5ed5f9c7a623983fe0c902f7ec0d796d14b45d8d2c8eec1`
- Verifier manifest SHA-256 `b77947153d8bf19f549a949a18a7444a8ce55d09c5925811ab457290ade25d67`

## Production verification

The HTTP regression uses the production wiring, coordinator and assessment route
in a local pipeline test profile with a frozen exclusion criterion. It covers
exact match, absent UEI, incorrect capture hash, missing metadata, expired
evidence, assessment before the snapshot date, and a verifier manifest with wrong
contents. An opt-in test uses the actual local Public V2 capture and is enabled by
setting `AMBER_TEST_SAM_CAPTURE` to its directory. Tests put screening criteria and
results in isolated databases.

This proves the offline pipeline path through the production components. The
target service still needs the integration deployed, the registered files and
database available to it, and a smoke run using its active profile. The default
agentic configuration is subject to its normal model and deployment admission
requirements.

The broader local regression run passed 154 tests and had two failures that also
reproduced on the unchanged main commit. The private deployment smoke test needs
POSIX `flock`, and the existing pre-qualification per-vendor agentic replay left
four fixture responses unused. The eight SAM tests, including the real-capture
HTTP check, passed.
