from datetime import date, timedelta

from sqlalchemy import select

from app.ingestion.prices import has_depth, needs_rewrite, replace_prices, upsert_prices
from app.models import FactPrice


def rows(closes, start=date(2026, 1, 5)):
    return [{"date": start + timedelta(days=i), "open": c, "high": c, "low": c, "close": c,
             "volume": 1e6} for i, c in enumerate(closes)]


def test_readjusted_history_is_detected_and_rewritten(db):
    upsert_prices(db, "T", rows([100, 102, 104]))
    assert not needs_rewrite(db, "T", rows([100, 102, 104, 105]))
    # a 2:1 split re-adjusts the past: stored 100/102/104 become 50/51/52
    adjusted = rows([50, 51, 52, 52.5])
    assert needs_rewrite(db, "T", adjusted)
    replace_prices(db, "T", adjusted)
    got = [p.close for p in db.scalars(select(FactPrice).order_by(FactPrice.date))]
    assert got == [50, 51, 52, 52.5]


def test_has_depth(db):
    upsert_prices(db, "T", rows([1, 2], start=date(2022, 1, 3)))
    assert has_depth(db, "T", date(2022, 1, 1))
    assert not has_depth(db, "T", date(2021, 6, 1))
