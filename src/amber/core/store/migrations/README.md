# Store migrations (Alembic)

DOC3-overall §3.5 and §3.12 hot spot 2; DOC4 merge point M2. Track A owns this folder and merges every revision.

- `versions/0001_baseline.py`: every core table in `core/store/schema.py`, plus the append-only triggers on `human_decision` and `egress_log`.
- Apply: `make db-upgrade` (uses `AMBER_DB_URL`, default `sqlite:///data/amber.db`), or `amber.core.store.migrate.upgrade(url)`. `open_store(url)` migrates before it starts the writer.
- Run with `python -m amber.core.store.migrate heads` to print the current head.

## One revision per PR

1. Define the specialist's tables in `src/amber/core/store/schema_<x>.py` on `schema.metadata`, with the specialist's table prefix (`bl_`, `pd_`, ...), a `scope_id` column on scoped tables, and nothing in `schema.py` itself.
2. Add one import line for it at the end of `schema.py` (the only edit there).
3. Generate exactly one revision whose `down_revision` is the current head:
   `uv run python -c "from alembic import command; from amber.core.store.migrate import alembic_config; command.revision(alembic_config('sqlite:///data/scratch.db'), message='<x>: tables', autogenerate=True, rev_id='000N_<x>')"`
   against a scratch database already upgraded to head. Read the generated file; keep only your tables.
4. `make db-upgrade` on an empty database and `pytest tests/integration/store` must pass: the drift test compares `schema.metadata` with the migrated database.
5. Open the PR flagged "shared line" (DOC4 §4.1b). Track A merges revisions one at a time, in order, and rebases the next one onto the new head (M2). Two open revisions with the same `down_revision` are never both merged.

A locked-contract change that needs a column follows the contract-change process (DOC3-overall §3.13) and carries its own revision.
