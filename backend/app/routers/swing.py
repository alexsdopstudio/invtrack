from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import BacktestRun, SwingBriefArchive, SwingIdea, SwingIdeaOutcome
from ..schemas import (
    ArchivedBrief,
    ArchivedBriefRow,
    BacktestRunOut,
    BacktestRunRow,
    SwingBrief,
    SwingIdeaOut,
    SwingReview,
    SwingRunOut,
)
from ..swing import backtest, ideas, service

router = APIRouter(prefix="/api/swing", tags=["swing"])


@router.get("/brief", response_model=SwingBrief)
def brief(db: Session = Depends(get_db)):
    """After-close brief: regime, sectors, events, new/open/closed ideas,
    every setup with the reason it is or isn't an idea, and a 7-day review."""
    return service.brief(db)


@router.get("/brief.md", response_class=PlainTextResponse)
def brief_markdown(db: Session = Depends(get_db)):
    return service.brief(db)["markdown"]


@router.get("/ideas", response_model=list[SwingIdeaOut])
def list_ideas(status: str = "all", limit: int = 200, db: Session = Depends(get_db)):
    """status: all | open | closed"""
    stmt = (
        select(SwingIdea).join(SwingIdeaOutcome)
        .options(selectinload(SwingIdea.outcome))
        .order_by(SwingIdea.created_on.desc(), SwingIdea.id.desc())
        .limit(limit)
    )
    if status == "open":
        stmt = stmt.where(SwingIdeaOutcome.status == "open")
    elif status == "closed":
        stmt = stmt.where(SwingIdeaOutcome.status != "open")
    elif status != "all":
        raise HTTPException(400, "status must be all, open or closed")
    return [ideas.idea_dict(i) for i in db.scalars(stmt)]


@router.get("/ideas/{idea_id}", response_model=SwingIdeaOut)
def get_idea(idea_id: int, db: Session = Depends(get_db)):
    idea = db.get(SwingIdea, idea_id)
    if idea is None:
        raise HTTPException(404, f"idea {idea_id} not found")
    return ideas.idea_dict(idea)


@router.get("/review", response_model=SwingReview)
def review(days: int | None = None, db: Session = Depends(get_db)):
    """Closed-idea metrics in R multiples; days=None means all history."""
    since = date.today() - timedelta(days=days) if days else None
    return ideas.review(db, since=since)


@router.post("/run", response_model=SwingRunOut)
def run(db: Session = Depends(get_db)):
    """Grade open ideas and generate today's (also runs after every ingest)."""
    return service.run_daily(db)


@router.get("/briefs", response_model=list[ArchivedBriefRow])
def archived_briefs(limit: int = 90, db: Session = Depends(get_db)):
    """Past briefs, newest first (one per market date)."""
    return db.scalars(
        select(SwingBriefArchive).order_by(SwingBriefArchive.as_of.desc()).limit(limit)
    ).all()


@router.get("/briefs/{as_of}", response_model=ArchivedBrief)
def archived_brief(as_of: date, db: Session = Depends(get_db)):
    row = db.get(SwingBriefArchive, as_of)
    if row is None:
        raise HTTPException(404, f"no archived brief for {as_of}")
    return row


@router.get("/vault.zip")
def vault_download(db: Session = Depends(get_db)):
    """Obsidian vault (briefs, ideas, ticker hubs) as a zip — unzip into
    your vault folder; files are regenerated on every export."""
    from ..vault import vault_zip

    return Response(
        vault_zip(db),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="invtrack-vault.zip"'},
    )


@router.post("/backtest", response_model=BacktestRunOut)
def run_backtest(years: int = 5, db: Session = Depends(get_db)):
    """Replay the swing rules point-in-time over the last `years` (in memory,
    never touching live ideas) and store the result. Can take a while on a
    large universe; `python -m app.cli backtest` does the same."""
    if not 1 <= years <= 10:
        raise HTTPException(400, "years must be between 1 and 10")
    start, end = backtest.default_window(years)
    out = backtest.run(db, start, end)
    return db.get(BacktestRun, out["id"])


@router.get("/backtests", response_model=list[BacktestRunRow])
def list_backtests(db: Session = Depends(get_db)):
    return db.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)).all()


@router.get("/backtests/latest", response_model=BacktestRunOut | None)
def latest_backtest(db: Session = Depends(get_db)):
    return db.scalar(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(1))
