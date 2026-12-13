"""yfinance daily OHLCV -> fact_price, idempotent on (ticker, date).

History depth comes from scoring.yaml `prices.history_years` (5 by default, so
the swing backtest has years of data, not months). yfinance prices are split-
and dividend-adjusted, which means PAST bars change after every dividend or
split. Each run fetches a short recent window and compares it with what is
stored; any disagreement on overlapping days means the series was re-adjusted,
so the full history is re-fetched and rewritten. Skipping existing dates
instead would leave old bars on the old scale and fake a "split" jump."""

import logging
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import FactPrice
from . import calls, targets

logger = logging.getLogger(__name__)


ADJUSTMENT_TOLERANCE = 0.001  # 0.1% close disagreement = re-adjusted series
RECENT_PERIOD = "3mo"


def needs_rewrite(db: Session, ticker: str, rows: list[dict[str, Any]]) -> bool:
    """True when stored closes disagree with freshly fetched ones on the same
    days — the provider re-adjusted history (dividend or split)."""
    if not rows:
        return False
    stored = dict(db.execute(select(FactPrice.date, FactPrice.close).where(
        FactPrice.ticker == ticker, FactPrice.date.in_([r["date"] for r in rows]))).all())
    for r in rows:
        old = stored.get(r["date"])
        if old and r["close"] and abs(r["close"] / old - 1) > ADJUSTMENT_TOLERANCE:
            return True
    return False


def replace_prices(db: Session, ticker: str, rows: list[dict[str, Any]]) -> int:
    """Overwrite every fetched day (insert missing ones)."""
    existing = {p.date: p for p in db.scalars(select(FactPrice).where(FactPrice.ticker == ticker))}
    count = 0
    for row in rows:
        cur = existing.get(row["date"])
        if cur is None:
            db.add(FactPrice(ticker=ticker, **row))
            count += 1
        else:
            for k, v in row.items():
                setattr(cur, k, v)
    db.commit()
    return count


def has_depth(db: Session, ticker: str, start: date) -> bool:
    first = db.scalar(select(func.min(FactPrice.date)).where(FactPrice.ticker == ticker))
    return first is not None and first <= start + timedelta(days=10)


def upsert_prices(db: Session, ticker: str, rows: list[dict[str, Any]]) -> int:
    existing = set(
        db.scalars(select(FactPrice.date).where(FactPrice.ticker == ticker))
    )
    count = 0
    for row in rows:
        if row["date"] in existing:
            continue
        db.add(FactPrice(ticker=ticker, **row))
        count += 1
    db.commit()
    return count


def _history_rows(history) -> list[dict[str, Any]]:
    rows = []
    for idx, r in history.iterrows():
        d = idx.date() if hasattr(idx, "date") else idx
        if not isinstance(d, date):
            continue
        rows.append(
            {
                "date": d,
                "open": float(r["Open"]),
                "high": float(r["High"]),
                "low": float(r["Low"]),
                "close": float(r["Close"]),
                "volume": float(r["Volume"]),
            }
        )
    return rows


def _record_rows(ticker: str, rows: list) -> None:
    # yfinance returns an empty frame (no exception) for unknown/delisted
    # symbols or when Yahoo throttles — that is a failed call, not a success.
    calls.record("yfinance", bool(rows), error=None if rows else "no bars returned", target=ticker)


def ingest(db: Session) -> int:
    import yfinance as yf

    from ..config import get_scoring_config

    # Benchmark closes are needed for excess-return comparisons (track record,
    # politician leaderboard); it is not scored or shown as a holding.
    # Sector ETFs feed the swing layer (sector relative strength, breadth).
    cfg = get_scoring_config()
    benchmark = cfg["benchmark_ticker"]
    etfs = list((cfg.get("swing") or {}).get("sector_etfs", {}).values())
    tickers = list(dict.fromkeys([*targets.target_tickers(db), benchmark, *etfs]))
    count = 0
    errors = []
    years = int((cfg.get("prices") or {}).get("history_years", 5))
    start = date.today() - timedelta(days=365 * years)
    for ticker in tickers:
        try:
            yft = yf.Ticker(ticker)
            if has_depth(db, ticker, start):
                recent = _history_rows(yft.history(period=RECENT_PERIOD, auto_adjust=True))
                _record_rows(ticker, recent)
                if not needs_rewrite(db, ticker, recent):
                    count += upsert_prices(db, ticker, recent)
                    continue
                logger.info("prices: %s history re-adjusted by the provider, rewriting", ticker)
            full = _history_rows(yft.history(period=f"{years}y", auto_adjust=True))
            _record_rows(ticker, full)
            count += replace_prices(db, ticker, full)
        except Exception as exc:  # noqa: BLE001 - per-ticker isolation
            logger.warning("prices failed for %s: %s", ticker, exc)
            calls.record("yfinance", False, error=str(exc), target=ticker)
            errors.append(f"{ticker}: {exc}")
    if errors and len(errors) == len(tickers):
        raise RuntimeError("; ".join(errors[:5]))
    return count
