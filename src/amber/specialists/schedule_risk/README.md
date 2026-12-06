# schedule_delivery_risk (`specialists/schedule_risk/`)

Schedule & delivery risk specialist (Track B, tier T1).

## Measured Reader & JVM Latency (B2 / P.13 row 5)
- Environment: Windows, Java 26.0.2, `JPype1==1.8.1`, `mpxj==16.10.0` (`-Djava.awt.headless=true -Xmx1024m`).
- Single process-wide JVM startup (`adapters/jvm.py::ensure_jvm`): `0.2001 s`.
- Per-file MPXJ read (`adapters/mpxj_reader.py::read_schedule_mpxj`):
  - Synthetic XER (3 activities, 2 relationships, `reader_agreement=True`): `0.1196 s`.
  - Synthetic MSPDI XML (2 activities, 1 relationship, `reader_agreement=True`): `0.2404 s`.
- Independent fallback: `adapters/raw_tables.py` parses XER, MSPDI XML, and CSV bundles in pure Python without importing `mpxj` or `jpype`.
