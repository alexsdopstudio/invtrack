from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..alerts import detect_alerts
from ..db import get_db
from ..ingestlog import daily as daily_log
from ..ingestion.runner import ALL_SOURCES, run_sources
from ..models import IngestionRun
from ..schemas import IngestDaily, IngestionRunOut
from ..scoring import engine
from ..swing import service as swing

router = APIRouter(prefix="/api/ingest", tags=["ingest"])


@router.post("/{source}", response_model=list[IngestionRunOut])
def ingest(source: str, db: Session = Depends(get_db)):
    """Run ingestion synchronously for one source (or 'all'), then recompute
    scores so the dashboard reflects the fresh data."""
    if source != "all" and source not in ALL_SOURCES:
        raise HTTPException(404, f"unknown source {source}; one of {ALL_SOURCES} or 'all'")
    sources = ALL_SOURCES if source == "all" else [source]
    runs = run_sources(db, sources)
    engine.compute_and_store(db)
    detect_alerts(db)
    swing.run_daily_safe(db)
    return runs


@router.get("/runs", response_model=list[IngestionRunOut])
def runs(
    limit: int = 50,
    day: date | None = None,
    source: str | None = None,
    db: Session = Depends(get_db),
):
    """Most recent runs, optionally for one UTC day and/or one source."""
    q = select(IngestionRun)
    if day is not None:
        start = datetime.combine(day, time.min, tzinfo=timezone.utc)
        q = q.where(IngestionRun.started_at >= start,
                    IngestionRun.started_at < start + timedelta(days=1))
    if source:
        q = q.where(IngestionRun.source == source)
    return db.scalars(q.order_by(IngestionRun.started_at.desc()).limit(limit)).all()


@router.get("/daily", response_model=IngestDaily)
def daily(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    """Day-by-day ingestion log: runs and outbound data calls that worked or
    failed, per source and per host (UTC days)."""
    return daily_log(db, days)
