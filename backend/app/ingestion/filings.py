"""SEC filings index -> fact_filing (8-K item codes, 10-Q, 10-K).

The data.sec.gov submissions feed already lists every recent filing with its
form type, filing date and — for 8-Ks — the item codes. That is enough for a
catalyst calendar without downloading documents: Item 2.02 is the earnings
release (it lands before the 10-Q), 4.02 a restatement, 5.02 an officer or
director change, and so on. Idempotent on accession number."""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DimTicker, FactFiling
from . import http, targets

logger = logging.getLogger(__name__)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}/{doc}"
FORMS = {"8-K", "8-K/A", "10-Q", "10-K", "10-Q/A", "10-K/A"}
LOOKBACK_DAYS = 180

# 8-K items: label + polarity for a swing trader. polarity -1 = a known red
# flag; 0 = informational (direction comes from the price reaction, if any).
ITEMS: dict[str, tuple[str, int, str]] = {
    "1.01": ("Material agreement", 0, "info"),
    "1.02": ("Material agreement terminated", 0, "info"),
    "1.03": ("Bankruptcy or receivership", -1, "serious"),
    "1.05": ("Material cybersecurity incident", -1, "warning"),
    "2.01": ("Acquisition or disposition completed", 0, "info"),
    "2.02": ("Results of operations (earnings release)", 0, "earnings"),
    "2.03": ("New material debt obligation", 0, "info"),
    "2.04": ("Debt acceleration triggered", -1, "serious"),
    "2.05": ("Exit or restructuring costs", -1, "warning"),
    "2.06": ("Material impairment", -1, "warning"),
    "3.01": ("Delisting notice / listing rule failure", -1, "serious"),
    "3.02": ("Unregistered equity sale (dilution)", -1, "warning"),
    "4.01": ("Auditor changed", -1, "warning"),
    "4.02": ("Prior financials no longer reliable (restatement)", -1, "serious"),
    "5.01": ("Change in control", 0, "info"),
    "5.02": ("Officer or director departure/appointment", 0, "info"),
    "5.07": ("Shareholder vote results", 0, "info"),
    "7.01": ("Regulation FD disclosure", 0, "info"),
    "8.01": ("Other events", 0, "info"),
}


def item_codes(items: str | None) -> list[str]:
    return [c.strip() for c in (items or "").split(",") if c.strip()]


def describe_items(items: str | None) -> list[dict[str, Any]]:
    out = []
    for code in item_codes(items):
        if code == "9.01":  # exhibits only
            continue
        label, polarity, kind = ITEMS.get(code, (f"Item {code}", 0, "info"))
        out.append({"code": code, "label": label, "polarity": polarity, "kind": kind})
    return out


def _d(value: str | None) -> date | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def parse_submissions(payload: dict[str, Any], ticker: str, since: date) -> list[dict[str, Any]]:
    recent = payload.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    cik = str(payload.get("cik", "")).zfill(10) if payload.get("cik") else None
    col = lambda name, i: (recent.get(name) or [None] * len(forms))[i]  # noqa: E731
    rows = []
    for i, form in enumerate(forms):
        if form not in FORMS:
            continue
        filed = _d(col("filingDate", i))
        if filed is None or filed < since:
            continue
        acc = col("accessionNumber", i)
        doc = col("primaryDocument", i)
        url = (DOC_URL.format(cik_int=int(cik), acc=acc.replace("-", ""), doc=doc)
               if cik and acc and doc else None)
        rows.append({
            "accession_no": acc,
            "ticker": ticker,
            "cik": cik,
            "form": form,
            "filing_date": filed,
            "report_date": _d(col("reportDate", i)),
            "items": col("items", i) or None,
            "primary_doc": doc,
            "url": url,
            "raw": {k: col(k, i) for k in (
                "accessionNumber", "filingDate", "reportDate", "form", "items",
                "primaryDocument", "primaryDocDescription", "acceptanceDateTime")},
        })
    return rows


def upsert_filings(db: Session, rows: list[dict[str, Any]]) -> int:
    existing = set(db.scalars(select(FactFiling.accession_no).where(
        FactFiling.accession_no.in_([r["accession_no"] for r in rows]))))
    count = 0
    for r in rows:
        if r["accession_no"] in existing:
            continue
        existing.add(r["accession_no"])
        db.add(FactFiling(**r))
        count += 1
    db.commit()
    return count


def ingest(db: Session) -> int:
    since = date.today() - timedelta(days=LOOKBACK_DAYS)
    dims = db.scalars(select(DimTicker).where(
        DimTicker.ticker.in_(targets.target_tickers(db)))).all()
    count, errors, any_success = 0, [], False
    with http.client() as client:
        for t in dims:
            if not t.cik:
                continue
            try:
                payload = http.sec_get(client, SUBMISSIONS_URL.format(cik=t.cik)).json()
                count += upsert_filings(db, parse_submissions(payload, t.ticker, since))
                any_success = True
            except Exception as exc:  # noqa: BLE001 - per-ticker isolation
                db.rollback()
                logger.warning("filings failed for %s: %s", t.ticker, exc)
                errors.append(f"{t.ticker}: {exc}")
    if errors and not any_success:
        raise RuntimeError("; ".join(errors[:5]))
    return count
