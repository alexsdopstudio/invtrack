"""USAspending.gov federal contract awards -> fact_contract (keyless API).

For each tracked ticker we search contract awards (types A-D) by recipient
name, derived from the company name with legal suffixes stripped, or from
an explicit override in scoring.yaml (swing.contracts.recipient_overrides).
The join company -> recipient is fuzzy by nature (subsidiaries file under
other names), so every row keeps the recipient name and a guard requires the
recipient to contain the search's first word. Idempotent on award id."""

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_scoring_config
from ..models import DimTicker, FactContract
from . import http, targets

logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
AWARD_URL = "https://www.usaspending.gov/award/{award_id}"
CONTRACT_TYPES = ["A", "B", "C", "D"]
FIELDS = ["Award ID", "Recipient Name", "Award Amount", "Start Date", "End Date",
          "Awarding Agency", "Awarding Sub Agency", "Description", "generated_internal_id"]
SUFFIXES = re.compile(
    r"\b(inc|incorporated|corp|corporation|co|company|holdings?|ltd|limited|plc|llc|lp|"
    r"group|the|class [a-z]|n\.?v|s\.?a|ag|se)\b\.?", re.I)


def recipient_query(name: str | None) -> str | None:
    if not name:
        return None
    q = SUFFIXES.sub(" ", name.replace(",", " ").replace(".", " "))
    q = re.sub(r"\s+", " ", q).strip()
    return q or None


def request_body(query: str, start: date, end: date, limit: int = 50) -> dict[str, Any]:
    return {
        "filters": {
            "award_type_codes": CONTRACT_TYPES,
            "recipient_search_text": [query],
            "time_period": [{"start_date": start.isoformat(), "end_date": end.isoformat()}],
        },
        "fields": FIELDS,
        "sort": "Award Amount",
        "order": "desc",
        "limit": limit,
        "page": 1,
    }


def _d(v: Any) -> date | None:
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date() if v else None
    except ValueError:
        return None


def parse_results(payload: dict[str, Any], ticker: str, query: str) -> list[dict[str, Any]]:
    first = query.split()[0].lower()
    rows = []
    for r in payload.get("results", []):
        recipient = r.get("Recipient Name") or ""
        award_id = r.get("generated_internal_id") or r.get("Award ID")
        if not award_id or first not in recipient.lower():
            continue
        rows.append({
            "award_id": str(award_id),
            "ticker": ticker,
            "recipient_name": recipient,
            "amount": float(r["Award Amount"]) if r.get("Award Amount") is not None else None,
            "start_date": _d(r.get("Start Date")),
            "end_date": _d(r.get("End Date")),
            "agency": r.get("Awarding Agency"),
            "sub_agency": r.get("Awarding Sub Agency"),
            "description": r.get("Description"),
            "raw": {**r, "matched_query": query},
        })
    return rows


def upsert_contracts(db: Session, rows: list[dict[str, Any]]) -> int:
    existing = set(db.scalars(select(FactContract.award_id).where(
        FactContract.award_id.in_([r["award_id"] for r in rows]))))
    count = 0
    for r in rows:
        if r["award_id"] in existing:
            continue
        existing.add(r["award_id"])
        db.add(FactContract(**r))
        count += 1
    db.commit()
    return count


def ingest(db: Session) -> int:
    ccfg = (get_scoring_config().get("swing") or {}).get("contracts") or {}
    overrides = ccfg.get("recipient_overrides") or {}
    end = date.today()
    start = end - timedelta(days=ccfg.get("ingest_days", 365))
    dims = db.scalars(select(DimTicker).where(DimTicker.ticker.in_(targets.target_tickers(db)))).all()
    count, errors, any_success = 0, [], False
    with http.client() as client:
        for dim in dims:
            query = overrides.get(dim.ticker) or recipient_query(dim.name)
            if not query:
                continue
            try:
                http.throttle()
                resp = client.post(SEARCH_URL, json=request_body(query, start, end))
                resp.raise_for_status()
                count += upsert_contracts(db, parse_results(resp.json(), dim.ticker, query))
                any_success = True
            except Exception as exc:  # noqa: BLE001 - per-ticker isolation
                db.rollback()
                logger.warning("contracts failed for %s: %s", dim.ticker, exc)
                errors.append(f"{dim.ticker}: {exc}")
    if errors and not any_success:
        raise RuntimeError("; ".join(errors[:5]))
    return count
