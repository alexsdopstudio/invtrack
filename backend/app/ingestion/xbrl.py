"""SEC XBRL companyfacts -> fact_xbrl (as-reported statements with filing
dates) + yfinance splits/dividends -> fact_corporate_action.

This is the point-in-time fundamentals history yfinance cannot give: every
value carries the date it was filed, and restatements are kept as new rows
with their own filing date. `fundamentals_pit` rebuilds TTM metrics "as known
on date d" from it.

One companyfacts JSON per company (~1-5 MB, keyless, data.sec.gov). Tickers
fetched within `xbrl.refresh_days` are skipped. Per ticker the stored rows
are replaced wholesale (the payload is the full history), so re-runs are
idempotent. A failure on one ticker never stops the others.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import get_scoring_config
from ..models import DimTicker, FactCorporateAction, FactXbrl
from . import calls, http, targets

logger = logging.getLogger(__name__)

COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

# Tags kept (taxonomy, tag, unit). Everything else in the payload is dropped.
TAGS: list[tuple[str, str, str]] = [
    # revenue — several tags across eras/industries; priority lives in fundamentals_pit
    *[("us-gaap", t, "USD") for t in (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RevenuesNetOfInterestExpense",
    )],
    *[("us-gaap", t, "USD") for t in (
        "OperatingIncomeLoss",
        "NetIncomeLoss",
        "GrossProfit",
        "CostOfRevenue",
        "CostOfGoodsAndServicesSold",
        "NetCashProvidedByUsedInOperatingActivities",
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        # balance sheet (instants)
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "LongTermDebt",
        "LongTermDebtNoncurrent",
        "LongTermDebtCurrent",
        "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
        "ShortTermBorrowings",
        "OtherShortTermBorrowings",
        "CommercialPaper",
        "Assets",
    )],
    ("us-gaap", "CommonStockSharesOutstanding", "shares"),  # fallback when the cover page has none
    # last resort for multi-class issuers whose per-class cover counts are
    # dimensional (not in companyfacts): META, V, ...
    ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares"),
    ("dei", "EntityCommonStockSharesOutstanding", "shares"),
]

FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A", "10-KT", "20-F", "20-F/A", "40-F", "40-F/A"}


def _d(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def parse_companyfacts(payload: dict[str, Any], min_end: date) -> list[dict[str, Any]]:
    """Flatten the kept tags into rows; drop exact repeats of a period's value.

    A 10-K restates the prior two years as comparatives: same period, same
    value, later filing date — no new information, so only the first filing
    of each value is kept. A changed value (restatement) is a new row."""
    facts = payload.get("facts") or {}
    rows: list[dict[str, Any]] = []
    for taxonomy, tag, unit in TAGS:
        entries = (((facts.get(taxonomy) or {}).get(tag) or {}).get("units") or {}).get(unit) or []
        by_period: dict[tuple, list[dict[str, Any]]] = {}
        for e in entries:
            if e.get("form") not in FORMS or e.get("val") is None or not e.get("filed"):
                continue
            end = _d(e.get("end"))
            if end is None or end < min_end:
                continue
            start = _d(e.get("start"))
            days = (end - start).days + 1 if start else 0
            by_period.setdefault((start, end), []).append(
                {"ticker": None, "tag": tag, "unit": unit, "period_start": start, "period_end": end,
                 "days": days, "value": float(e["val"]), "form": e.get("form"), "fy": e.get("fy"),
                 "fp": e.get("fp"), "filed": _d(e["filed"]), "accn": e.get("accn")})
        for items in by_period.values():
            items.sort(key=lambda r: (r["filed"], r["accn"] or ""))
            last_value = None
            seen_filed: set[date] = set()
            for r in items:
                if r["value"] == last_value or r["filed"] in seen_filed:
                    continue  # repeated comparative, or two accns the same day
                rows.append(r)
                last_value = r["value"]
                seen_filed.add(r["filed"])
    return rows


def store(db: Session, ticker: str, rows: Iterable[dict[str, Any]]) -> int:
    db.execute(delete(FactXbrl).where(FactXbrl.ticker == ticker))
    n = 0
    for r in rows:
        db.add(FactXbrl(**{**r, "ticker": ticker}))
        n += 1
    db.commit()
    return n


def actions_from_frame(frame) -> list[dict[str, Any]]:
    """yfinance Ticker.actions -> rows (dividends > 0, splits != 0/1)."""
    out = []
    if frame is None or getattr(frame, "empty", True):
        return out
    for idx, r in frame.iterrows():
        d = idx.date() if hasattr(idx, "date") else idx
        div = float(r.get("Dividends", 0) or 0)
        split = float(r.get("Stock Splits", 0) or 0)
        if div > 0:
            out.append({"date": d, "kind": "dividend", "value": div})
        if split and split != 1.0:
            out.append({"date": d, "kind": "split", "value": split})
    return out


def store_actions(db: Session, ticker: str, rows: list[dict[str, Any]]) -> int:
    db.execute(delete(FactCorporateAction).where(FactCorporateAction.ticker == ticker))
    for r in rows:
        db.add(FactCorporateAction(ticker=ticker, **r))
    db.commit()
    return len(rows)


def xbrl_tickers(db: Session) -> list[str]:
    """Discovery targets + the fixed universe (the validation set)."""
    return list(dict.fromkeys([*targets.target_tickers(db), *targets.universe_tickers()]))


def ingest(db: Session, tickers: list[str] | None = None) -> int:
    import yfinance as yf

    cfg = get_scoring_config().get("xbrl") or {}
    refresh = timedelta(days=int(cfg.get("refresh_days", 7)))
    min_end = date.fromisoformat(str(cfg.get("min_period_end", "2015-01-01")))
    tickers = tickers or xbrl_tickers(db)
    ciks = dict(db.execute(select(DimTicker.ticker, DimTicker.cik).where(DimTicker.ticker.in_(tickers))).all())
    fresh = dict(db.execute(select(FactXbrl.ticker, func.max(FactXbrl.ingested_at))
                            .where(FactXbrl.ticker.in_(tickers)).group_by(FactXbrl.ticker)).all())
    now = datetime.now(timezone.utc)
    total, errors, done = 0, [], 0
    with http.client() as client:
        for t in tickers:
            cik = ciks.get(t)
            if not cik:
                continue  # not an SEC registrant we know (ETF, foreign, unknown)
            last = fresh.get(t)
            if last is not None and now - (last if last.tzinfo else last.replace(tzinfo=timezone.utc)) < refresh:
                continue
            try:
                payload = http.sec_get(client, COMPANYFACTS_URL.format(cik=str(cik).zfill(10))).json()
                rows = parse_companyfacts(payload, min_end)
                total += store(db, t, rows)
                done += 1
            except Exception as exc:  # one company never blocks the rest
                db.rollback()
                errors.append(f"{t}: {exc}")
                logger.warning("xbrl %s failed: %s", t, exc)
                continue
            try:
                frame = yf.Ticker(t).actions
                acts = actions_from_frame(frame)
                calls.record("yfinance", True, target=t)
                store_actions(db, t, acts)
            except Exception as exc:
                db.rollback()
                calls.record("yfinance", False, error=str(exc)[:200], target=t)
                logger.warning("corporate actions %s failed: %s", t, exc)
    logger.info("xbrl: %d tickers refreshed, %d rows, %d errors", done, total, len(errors))
    if errors and not done:
        raise RuntimeError(f"xbrl: every ticker failed ({errors[:3]})")
    return total
