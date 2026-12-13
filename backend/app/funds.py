"""Read model over fact_fund_holding: what tracked funds hold and how each
position changed between a fund's two latest 13F periods.

Change kinds: new (absent last period), added / reduced (share count moved by
more than funds.change_threshold), held, exited (present last period, gone
now). Only long equity positions (no PUT/CALL rows) are classified; options
are listed separately as-is. Everything is as of the latest *public* filing —
13Fs lag the quarter end by up to 45 days."""

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_scoring_config
from .models import FactFundHolding


def _cfg() -> dict[str, Any]:
    return get_scoring_config().get("funds") or {}


def classify(cur: float | None, prev: float | None, threshold: float) -> str:
    if not prev:
        return "new"
    if not cur:
        return "exited"
    ch = (cur - prev) / prev
    if ch > threshold:
        return "added"
    if ch < -threshold:
        return "reduced"
    return "held"


def fund_changes(db: Session, as_of: date | None = None) -> list[dict[str, Any]]:
    """Per fund: latest period, total value, and every long position with its
    change vs the previous period. `as_of` filters to filings public by then."""
    threshold = float(_cfg().get("change_threshold", 0.10))
    q = select(FactFundHolding)
    if as_of:
        q = q.where(FactFundHolding.filing_date <= as_of)
    rows = db.scalars(q).all()
    by_fund: dict[str, list[FactFundHolding]] = defaultdict(list)
    for r in rows:
        by_fund[r.fund_cik].append(r)

    out = []
    for cik, holdings in by_fund.items():
        periods = sorted({h.period for h in holdings}, reverse=True)
        latest = periods[0]
        prev_period = periods[1] if len(periods) > 1 else None
        cur = {(h.cusip): h for h in holdings if h.period == latest and not h.put_call}
        prev = {(h.cusip): h for h in holdings if h.period == prev_period and not h.put_call}
        total = sum(h.value or 0 for h in cur.values())
        positions = []
        for cusip in set(cur) | (set(prev) if prev_period else set()):
            c, p = cur.get(cusip), prev.get(cusip)
            ref = c or p
            kind = classify(c.shares if c else None, p.shares if p else None, threshold) \
                if prev_period else "held"
            positions.append({
                "cusip": cusip, "issuer": ref.issuer, "ticker": ref.ticker,
                "value": c.value if c else 0.0, "shares": c.shares if c else 0.0,
                "prev_shares": p.shares if p else None,
                "weight": (c.value / total) if (c and total) else 0.0,
                "change": kind,
            })
        positions.sort(key=lambda x: (x["change"] == "exited", -(x["value"] or 0)))
        first = holdings[0]
        latest_filing = max(h.filing_date for h in holdings if h.period == latest)
        options = [{"issuer": h.issuer, "ticker": h.ticker, "put_call": h.put_call, "value": h.value}
                   for h in holdings if h.period == latest and h.put_call]
        out.append({
            "fund_cik": cik, "fund_name": first.fund_name, "period": latest,
            "prev_period": prev_period, "filing_date": latest_filing,
            "total_value": total, "positions": positions, "options": options,
            "source": "sec_edgar_13f",
        })
    out.sort(key=lambda f: -f["total_value"])
    return out


def ticker_funds(db: Session, ticker: str, as_of: date | None = None) -> list[dict[str, Any]]:
    """Tracked funds holding (or having just exited) this ticker."""
    t = ticker.upper()
    res = []
    for f in fund_changes(db, as_of):
        for p in f["positions"]:
            if p["ticker"] == t:
                res.append({"fund_cik": f["fund_cik"], "fund_name": f["fund_name"],
                            "period": f["period"], "filing_date": f["filing_date"], **p})
    return res
