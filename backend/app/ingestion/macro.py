"""FRED daily series -> fact_macro, via the keyless CSV download
(fred.stlouisfed.org/graph/fredgraph.csv?id=SERIES). No API key needed.

Series are configured under swing.macro in scoring.yaml. Market series like
these are not revised after the fact, so the latest vintage is effectively
point-in-time; the regime still only reads observations dated before as_of."""

import csv
import io
import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_scoring_config
from ..models import FactMacro
from . import http

logger = logging.getLogger(__name__)

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}"
HISTORY_DAYS = 400


def parse_csv(text: str, series_id: str) -> list[dict]:
    """FRED CSV: header 'observation_date' (older: 'DATE') + series column;
    missing values are '.'."""
    rows = []
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or len(header) < 2:
        raise ValueError(f"unexpected FRED CSV header for {series_id}: {header}")
    for rec in reader:
        if len(rec) < 2 or rec[1] in (".", ""):
            continue
        try:
            d = datetime.strptime(rec[0], "%Y-%m-%d").date()
            rows.append({"series_id": series_id, "date": d, "value": float(rec[1])})
        except ValueError:
            continue
    return rows


def upsert_series(db: Session, series_id: str, rows: list[dict]) -> int:
    existing = {r: v for r, v in db.execute(
        select(FactMacro.date, FactMacro.value).where(FactMacro.series_id == series_id))}
    count = 0
    for row in rows:
        if row["date"] in existing:
            continue
        db.add(FactMacro(**row))
        count += 1
    db.commit()
    return count


def series_ids() -> list[str]:
    macro = (get_scoring_config().get("swing") or {}).get("macro") or {}
    return [s for s in (macro.get("credit_spread_series"), macro.get("vix_series")) if s]


def ingest(db: Session) -> int:
    start = (date.today() - timedelta(days=HISTORY_DAYS)).isoformat()
    count, errors, any_success = 0, [], False
    with http.client() as client:
        for sid in series_ids():
            try:
                http.throttle()
                resp = client.get(CSV_URL.format(series=sid, start=start))
                resp.raise_for_status()
                count += upsert_series(db, sid, parse_csv(resp.text, sid))
                any_success = True
            except Exception as exc:  # noqa: BLE001 - per-series isolation
                db.rollback()
                logger.warning("macro series %s failed: %s", sid, exc)
                errors.append(f"{sid}: {exc}")
    if errors and not any_success:
        raise RuntimeError("; ".join(errors))
    return count
