from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..funds import fund_changes
from ..schemas import FundOut

router = APIRouter(prefix="/api", tags=["funds"])


@router.get("/funds", response_model=list[FundOut])
def funds(db: Session = Depends(get_db)):
    """Tracked funds' latest 13F-HR positions with quarter-over-quarter
    changes (new / added / reduced / held / exited). 13Fs are filed up to
    45 days after quarter end: lagging context, not a timing signal."""
    return fund_changes(db)
