import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.datafiles import build_duckdb, export_files, import_files
from app.db import Base
from app.models import FactPrice, IngestionRun, WatchlistItem


def _seed(db):
    db.add_all([
        FactPrice(ticker="AAA", date=date(2026, 1, 2), open=1.0, high=2.0, low=0.5, close=1.5, volume=100),
        FactPrice(ticker="AAA", date=date(2026, 1, 5), open=1.5, high=2.5, low=1.0, close=2.0, volume=200),
        WatchlistItem(ticker="AAA", notes="x"),
        IngestionRun(source="prices", status="ok", rows_upserted=2,
                     started_at=datetime(2026, 1, 5, 7, tzinfo=timezone.utc),
                     calls_ok=1, calls_failed=0,
                     call_detail={"yfinance": {"ok": 1, "failed": 0, "statuses": {"ok": 1}, "errors": []}}),
        IngestionRun(source="macro", status="error", error="boom",
                     started_at=datetime(2026, 1, 5, 8, tzinfo=timezone.utc)),  # call_detail NULL
    ])
    db.commit()


def _fresh():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def test_round_trip_is_exact(db, tmp_path):
    _seed(db)
    manifest = export_files(db.get_bind(), tmp_path)
    assert manifest["tables"]["fact_price"] == 2
    assert json.loads((tmp_path / "manifest.json").read_text())["format_version"] == 1

    target = _fresh()
    counts = import_files(target, tmp_path)
    assert counts["fact_price"] == 2 and counts["ingestion_run"] == 2
    s = sessionmaker(bind=target)()
    runs = s.scalars(select(IngestionRun).order_by(IngestionRun.id)).all()
    assert runs[0].call_detail["yfinance"]["ok"] == 1
    assert runs[1].call_detail is None  # SQL NULL, not the JSON literal 'null'
    from sqlalchemy import text
    assert s.execute(text("SELECT call_detail IS NULL FROM ingestion_run WHERE id = :i"),
                     {"i": runs[1].id}).scalar() == 1
    assert runs[0].started_at.replace(tzinfo=None) == datetime(2026, 1, 5, 7)
    assert s.scalar(select(FactPrice.close).where(FactPrice.date == date(2026, 1, 5))) == 2.0


def test_import_refuses_non_empty_target_without_replace(db, tmp_path):
    _seed(db)
    export_files(db.get_bind(), tmp_path)
    target = _fresh()
    import_files(target, tmp_path)
    with pytest.raises(ValueError, match="not empty"):
        import_files(target, tmp_path)
    counts = import_files(target, tmp_path, replace=True)
    assert counts["fact_price"] == 2  # replaced, not duplicated


def test_duckdb_reads_the_export(db, tmp_path):
    _seed(db)
    export_files(db.get_bind(), tmp_path / "x")
    assert build_duckdb(tmp_path / "x", tmp_path / "inv.duckdb") >= 3
    import duckdb

    con = duckdb.connect(str(tmp_path / "inv.duckdb"), read_only=True)
    assert con.execute("SELECT SUM(volume) FROM fact_price").fetchall()[0][0] == 300


def test_restore_sqlite_from_older_export_then_skips(db, tmp_path):
    from pathlib import Path

    from app.datafiles import restore_sqlite

    _seed(db)
    export_files(db.get_bind(), tmp_path / "exp")
    # Pretend the export was taken at an older schema revision.
    m = json.loads((tmp_path / "exp" / "manifest.json").read_text())
    m["alembic_revision"] = "e5789a4b67ec"  # before ingestion call tracking
    (tmp_path / "exp" / "manifest.json").write_text(json.dumps(m))
    ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    url = f"sqlite:///{tmp_path / 'r.db'}"
    msg = restore_sqlite(url, tmp_path / "exp", ini)
    assert msg.startswith("restored"), msg
    s = sessionmaker(bind=create_engine(url))()
    assert s.scalar(select(FactPrice.close).where(FactPrice.date == date(2026, 1, 5))) == 2.0
    assert s.scalars(select(IngestionRun)).first().calls_ok is None  # column dropped in the older export? kept NULL
    assert restore_sqlite(url, tmp_path / "exp", ini).startswith("skipped: r.db already has data")
    assert restore_sqlite("postgresql+psycopg://x/y", tmp_path / "exp", ini).startswith("skipped")
