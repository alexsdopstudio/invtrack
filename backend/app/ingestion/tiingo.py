"""Opt-in second price source: Tiingo end-of-day prices -> fact_price_alt.

Disabled unless TIINGO_API_KEY is set (free account at tiingo.com). Used only
by the data-quality cross-check against yfinance; nothing scores off it. The
key goes in the Authorization header, never in a URL or the stored payload."""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_scoring_config, get_settings
from ..models import FactPriceAlt
from . import targets
from .calls import CountingClient

logger = logging.getLogger(__name__)

PRICES_URL = "https://api.tiingo.com/tiingo/daily/{ticker}/prices"


def enabled() -> bool:
    return bool(get_settings().tiingo_api_key)


def parse_prices(payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for r in payload or []:
        try:
            d = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00")).date()
        except (KeyError, ValueError):
            continue
        rows.append({"date": d, "close": r.get("close"), "adj_close": r.get("adjClose"),
                     "volume": r.get("volume"), "raw": r})
    return rows


def upsert_alt(db: Session, ticker: str, rows: list[dict[str, Any]], source: str = "tiingo") -> int:
    existing = set(db.scalars(select(FactPriceAlt.date).where(
        FactPriceAlt.ticker == ticker, FactPriceAlt.source == source)))
    n = 0
    for r in rows:
        if r["date"] in existing:
            continue
        db.add(FactPriceAlt(ticker=ticker, source=source, **r))
        n += 1
    db.commit()
    return n


def ingest(db: Session) -> int:
    if not enabled():
        logger.info("tiingo: TIINGO_API_KEY not set — cross-check source disabled")
        return 0
    cfg = get_scoring_config()
    days = int((cfg.get("data_quality") or {}).get("cross_check_days", 120))
    tickers = [*targets.target_tickers(db), cfg["benchmark_ticker"]]
    start = (date.today() - timedelta(days=days)).isoformat()
    headers = {"Authorization": f"Token {get_settings().tiingo_api_key}"}
    count, errors = 0, []
    with CountingClient(timeout=30.0, headers=headers) as client:
        for t in tickers:
            try:
                resp = client.get(PRICES_URL.format(ticker=t.replace(".", "-")),
                                  params={"startDate": start})
                resp.raise_for_status()
                count += upsert_alt(db, t, parse_prices(resp.json()))
            except Exception as exc:  # noqa: BLE001 - per-ticker isolation
                db.rollback()
                logger.warning("tiingo failed for %s: %s", t, exc)
                errors.append(f"{t}: {exc}")
    if errors and len(errors) == len(tickers):
        raise RuntimeError("; ".join(errors[:5]))
    return count
