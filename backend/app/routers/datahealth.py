from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..dataquality import report
from ..db import get_db
from ..schemas import DataHealth

router = APIRouter(prefix="/api", tags=["data-health"])


@router.get("/data-health", response_model=DataHealth)
def data_health(db: Session = Depends(get_db)):
    """Automatic data-quality checks on prices, macro series, earnings
    calendar vs 8-K, and the last run of every ingestion source."""
    return report(db)
