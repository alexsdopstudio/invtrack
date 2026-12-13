"""Database <-> files. Every table is written to one Parquet file plus a
manifest.json (row counts, schema revision), so the data lives as plain
files: commit them, copy them, query them directly with DuckDB
(`SELECT * FROM 'data/fact_price.parquet'`), or load them back into any
database InvTrack supports (SQLite file, Supabase Postgres) with
import_files(). JSON columns are stored as JSON text; datetimes as UTC.

    python -m app.cli export-data --dir ../data [--duckdb ../data/invtrack.duckdb]
    python -m app.cli import-data --dir ../data [--replace]
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, Numeric, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.sql.schema import Column, Table

from .db import Base

FORMAT_VERSION = 1
BATCH = 20_000


def _arrow_type(col: Column) -> pa.DataType:
    t = col.type
    if isinstance(t, JSON) or getattr(t, "impl", None).__class__ is JSON or isinstance(
        getattr(t, "impl", None), JSON
    ):
        return pa.string()
    if isinstance(t, Boolean):
        return pa.bool_()
    if isinstance(t, Integer):
        return pa.int64()
    if isinstance(t, (Float, Numeric)):
        return pa.float64()
    if isinstance(t, DateTime):
        return pa.timestamp("us", tz="UTC")
    if isinstance(t, Date):
        return pa.date32()
    return pa.string()


def _is_json(col: Column) -> bool:
    t = col.type
    return isinstance(t, JSON) or isinstance(getattr(t, "impl", None), JSON)


def _to_cell(col: Column, value: Any) -> Any:
    if value is None:
        return None
    if _is_json(col):
        return json.dumps(value, default=str, sort_keys=True)
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)  # stored naive by SQLite = UTC
    return value


def _from_cell(col: Column, value: Any) -> Any:
    if value is None:
        return None
    if _is_json(col):
        return json.loads(value)
    return value


def _tables() -> list[Table]:
    return list(Base.metadata.sorted_tables)  # FK-safe order


def _insert_table(table: Table) -> Table:
    """Copy of `table` whose JSON columns store Python None as SQL NULL
    (plain JSON would write the JSON literal 'null')."""
    from sqlalchemy import MetaData
    from sqlalchemy.dialects.postgresql import JSONB

    copy = table.to_metadata(MetaData())
    for col in copy.columns:
        if _is_json(col):
            col.type = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    return copy


def _revision(conn: Connection) -> str | None:
    from sqlalchemy import inspect

    if not inspect(conn).has_table("alembic_version"):
        return None  # created with create_all (tests, init-db)
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def export_files(engine: Engine, out_dir: str | Path) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with engine.connect() as conn:
        revision = _revision(conn)
        for table in _tables():
            cols = list(table.columns)
            schema = pa.schema([pa.field(c.name, _arrow_type(c)) for c in cols])
            path = out / f"{table.name}.parquet"
            tmp = path.with_suffix(".parquet.tmp")
            n = 0
            order = [c for c in table.primary_key.columns]
            result = conn.execution_options(stream_results=True).execute(
                select(table).order_by(*order)
            )
            with pq.ParquetWriter(tmp, schema, compression="zstd") as writer:
                while True:
                    rows = result.fetchmany(BATCH)
                    if not rows:
                        break
                    data = {c.name: [_to_cell(c, r._mapping[c]) for r in rows] for c in cols}
                    writer.write_table(pa.Table.from_pydict(data, schema=schema))
                    n += len(rows)
            tmp.replace(path)
            counts[table.name] = n
    manifest = {
        "format_version": FORMAT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "alembic_revision": revision,
        "tables": counts,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _batches(path: Path, table: Table) -> Iterable[list[dict[str, Any]]]:
    cols = {c.name: c for c in table.columns}
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=BATCH):
        names = [n for n in batch.schema.names if n in cols]  # tolerate dropped columns
        pydict = batch.to_pydict()
        yield [
            {n: _from_cell(cols[n], pydict[n][i]) for n in names}
            for i in range(batch.num_rows)
        ]


def import_files(engine: Engine, in_dir: str | Path, replace: bool = False) -> dict[str, int]:
    """Load an export into the database behind `engine`, whose schema must
    already be at the export's revision (run `alembic upgrade head` first).
    replace=True empties every table first; otherwise the target must be
    empty (rows are inserted, not merged)."""
    src = Path(in_dir)
    manifest = json.loads((src / "manifest.json").read_text())
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"unsupported export format {manifest.get('format_version')}")
    counts: dict[str, int] = {}
    with engine.begin() as conn:
        target_rev = _revision(conn)
        if manifest.get("alembic_revision") and target_rev and target_rev != manifest["alembic_revision"]:
            raise ValueError(
                f"schema mismatch: export is at {manifest['alembic_revision']}, database at {target_rev}"
                " — run `alembic upgrade head` (and re-export from an up-to-date database)"
            )
        from sqlalchemy import inspect

        insp = inspect(conn)
        # Only tables/columns the target actually has: restore_sqlite fills a
        # database at the export's (possibly older) revision, and models may
        # already know newer columns — those stay NULL until migrations run.
        tables = [t for t in _tables() if insp.has_table(t.name)]
        present = {t.name: {c["name"] for c in insp.get_columns(t.name)} for t in tables}
        if replace:
            for table in reversed(tables):
                conn.execute(table.delete())
        else:
            busy = [t.name for t in tables if conn.execute(select(text("1")).select_from(t).limit(1)).first() is not None]
            if busy:
                raise ValueError(f"target is not empty ({', '.join(busy[:5])}…) — pass --replace")
        for table in tables:
            path = src / f"{table.name}.parquet"
            if not path.exists():
                counts[table.name] = 0
                continue
            n = 0
            target = _insert_table(table)
            keep = present[table.name]
            for rows in _batches(path, table):
                if rows:
                    rows = [{k: v for k, v in r.items() if k in keep} for r in rows]
                    conn.execute(target.insert(), rows)
                    n += len(rows)
            counts[table.name] = n
        if conn.dialect.name == "postgresql":
            # Explicit ids were inserted: move serial sequences past them.
            for table in tables:
                pk = list(table.primary_key.columns)
                if len(pk) == 1 and isinstance(pk[0].type, Integer) and counts.get(table.name):
                    conn.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                        f"(SELECT MAX({pk[0].name}) FROM {table.name}))"
                    ))
    return counts


def build_duckdb(in_dir: str | Path, db_path: str | Path) -> int:
    """Materialise the Parquet export as a DuckDB database file (one table
    per Parquet file) for ad-hoc analysis. Rebuilt from scratch each time."""
    import duckdb

    src = Path(in_dir)
    db_path = Path(db_path)
    db_path.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        files = sorted(src.glob("*.parquet"))
        for f in files:
            con.execute(f'CREATE TABLE "{f.stem}" AS SELECT * FROM read_parquet(?)', [str(f)])
    finally:
        con.close()
    return len(files)


def has_rows(engine: Engine) -> bool:
    from sqlalchemy import inspect

    with engine.connect() as conn:
        insp = inspect(conn)
        return any(
            insp.has_table(t.name)
            and conn.execute(select(text("1")).select_from(t).limit(1)).first() is not None
            for t in _tables()
        )


def restore_sqlite(database_url: str, in_dir: str | Path, alembic_ini: str | Path) -> str:
    """Bring a local SQLite database to the state of a data/ export, for
    fresh cloud sessions. Never touches a database that already has rows,
    and only ever SQLite (it recreates the file). The export may be at an
    older schema revision than the code: the file is created at the
    export's revision, filled, then upgraded to head with the normal
    migrations. Returns a one-line status."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        return f"skipped: restore only recreates local SQLite files, not {url.get_backend_name()}"
    src = Path(in_dir)
    if not (src / "manifest.json").exists():
        return f"skipped: no export in {src}"
    manifest = json.loads((src / "manifest.json").read_text())
    db_file = Path(url.database)
    if db_file.exists():
        engine = create_engine(database_url)
        try:
            if has_rows(engine):
                return f"skipped: {db_file.name} already has data"
        finally:
            engine.dispose()
        db_file.unlink()

    cfg = Config(str(alembic_ini))
    cfg.attributes["database_url"] = database_url  # read by alembic/env.py
    rev = manifest.get("alembic_revision") or "head"
    command.upgrade(cfg, rev)
    engine = create_engine(database_url)
    try:
        counts = import_files(engine, src)
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
    return (f"restored {sum(counts.values())} rows from {src} "
            f"(exported {manifest.get('exported_at')}, schema {rev} -> head)")
