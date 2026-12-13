# data/ — the database as files

One Parquet file per table + `manifest.json` (export time, schema revision, row counts).
Written by `python -m app.cli export-data --dir ../data` from whatever `DATABASE_URL` points at.

**Query directly with DuckDB** (no import needed):

```sql
SELECT ticker, max(date), count(*) FROM 'data/fact_price.parquet' GROUP BY 1;
SELECT * FROM 'data/ingestion_run.parquet' ORDER BY started_at DESC;
```

or build a `.duckdb` file: `python -m app.cli export-data --dir ../data --duckdb ../data/invtrack.duckdb`
(git-ignored, rebuilt from the Parquet files).

**Load into a database** (SQLite file or Supabase Postgres) — schema first, then data:

```bash
cd backend
DATABASE_URL=... .venv/bin/alembic upgrade head
DATABASE_URL=... .venv/bin/python -m app.cli import-data --dir ../data   # --replace to overwrite
```

The export must be at the same schema revision as the target (`manifest.json` → `alembic_revision`).
JSON columns are JSON text, datetimes UTC. Raw source payloads are included (provenance), never API keys.

**Cloud sessions** restore automatically: the environment setup script runs
`python -m app.cli restore-data --dir ../data`, which fills `backend/invtrack.db` only if it is empty.
