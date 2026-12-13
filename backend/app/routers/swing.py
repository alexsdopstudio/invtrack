from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import SwingIdea, SwingIdeaOutcome
from ..schemas import SwingBrief, SwingIdeaOut, SwingReview, SwingRunOut
from ..swing import ideas, service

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
