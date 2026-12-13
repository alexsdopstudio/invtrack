"""13F-HR institutional holdings of tracked funds -> fact_fund_holding.

For each fund CIK in scoring.yaml (funds.tracked) we read the submissions
feed, take the latest N original 13F-HR filings, locate the information
table XML through the filing's index.json and parse it. Positions are
aggregated per (filing, CUSIP, put/call). 13F reports CUSIPs and issuer names,
not tickers: we map issuer names to known companies (dim_ticker) after
stripping legal suffixes, and leave the ticker empty when there's no exact
match — never a guess."""

import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_scoring_config
from ..models import DimTicker, FactFundHolding
from . import http
from .contracts import recipient_query

logger = logging.getLogger(__name__)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}/index.json"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}/{doc}"
# 13F values were reported in thousands of dollars until this date.
VALUE_IN_DOLLARS_SINCE = date(2023, 1, 3)


def _d(v: str | None) -> date | None:
    try:
        return datetime.strptime(v, "%Y-%m-%d").date() if v else None
    except ValueError:
        return None


def recent_13f(submissions: dict[str, Any], quarters: int) -> list[dict[str, Any]]:
    recent = submissions.get("filings", {}).get("recent", {})
    out = []
    for i, form in enumerate(recent.get("form", [])):
        if form != "13F-HR":
            continue
        out.append({
            "accession_no": recent["accessionNumber"][i],
            "filing_date": _d(recent["filingDate"][i]),
            "period": _d((recent.get("reportDate") or [None] * (i + 1))[i]),
            "primary_doc": recent["primaryDocument"][i],
        })
    out.sort(key=lambda f: (f["period"] or date.min, f["filing_date"] or date.min), reverse=True)
    # one filing per period (latest original wins)
    seen, unique = set(), []
    for f in out:
        if f["period"] in seen:
            continue
        seen.add(f["period"])
        unique.append(f)
    return unique[:quarters]


def info_table_doc(index_payload: dict[str, Any], primary_doc: str | None) -> str | None:
    primary = (primary_doc or "").rpartition("/")[2]
    for item in index_payload.get("directory", {}).get("item", []):
        name = item.get("name", "")
        if name.lower().endswith(".xml") and name != primary and name != "primary_doc.xml":
            return name
    return None


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def parse_info_table(xml_text: str) -> list[dict[str, Any]]:
    """Rows: issuer, title_class, cusip, value (as filed), shares, put_call."""
    root = ET.fromstring(xml_text)
    rows = []
    for el in root.iter():
        if _local(el.tag) != "infoTable":
            continue
        fields: dict[str, str] = {}
        for child in el.iter():
            name = _local(child.tag)
            if child.text and child.text.strip():
                fields[name] = child.text.strip()
        try:
            value = float(fields.get("value", "0").replace(",", ""))
        except ValueError:
            value = None
        try:
            shares = float(fields.get("sshPrnamt", "0").replace(",", ""))
        except ValueError:
            shares = None
        rows.append({
            "issuer": fields.get("nameOfIssuer", ""),
            "title_class": fields.get("titleOfClass"),
            "cusip": fields.get("cusip", "").upper(),
            "value": value,
            "shares": shares if fields.get("sshPrnamtType", "SH") == "SH" else None,
            "put_call": (fields.get("putCall") or "").upper(),
        })
    return rows


def aggregate(rows: list[dict[str, Any]], filing_date: date) -> list[dict[str, Any]]:
    scale = 1.0 if filing_date >= VALUE_IN_DOLLARS_SINCE else 1000.0
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        if not r["cusip"]:
            continue
        key = (r["cusip"], r["put_call"])
        a = agg.setdefault(key, {**r, "value": 0.0, "shares": 0.0})
        a["value"] += (r["value"] or 0.0) * scale
        a["shares"] += r["shares"] or 0.0
    return list(agg.values())


def name_index(db: Session) -> dict[str, str]:
    """Normalized company name -> ticker (shortest ticker wins on ties, e.g.
    the common share class)."""
    index: dict[str, str] = {}
    for t, name in db.execute(select(DimTicker.ticker, DimTicker.name)):
        key = (recipient_query(name) or "").upper()
        if key and (key not in index or len(t) < len(index[key])):
            index[key] = t
    return index


def map_ticker(issuer: str, index: dict[str, str]) -> str | None:
    return index.get((recipient_query(issuer) or "").upper())


def upsert_holdings(db: Session, fund_cik: str, fund_name: str, filing: dict[str, Any],
                    rows: list[dict[str, Any]], index: dict[str, str]) -> int:
    exists = db.scalar(select(FactFundHolding.id).where(
        FactFundHolding.accession_no == filing["accession_no"]).limit(1))
    if exists:
        return 0
    for r in rows:
        db.add(FactFundHolding(
            fund_cik=fund_cik, fund_name=fund_name, accession_no=filing["accession_no"],
            period=filing["period"], filing_date=filing["filing_date"], cusip=r["cusip"],
            issuer=r["issuer"], title_class=r["title_class"], ticker=map_ticker(r["issuer"], index),
            value=r["value"], shares=r["shares"], put_call=r["put_call"]))
    db.commit()
    return len(rows)


def ingest(db: Session) -> int:
    cfg = get_scoring_config().get("funds") or {}
    tracked: dict[str, str] = {str(k).zfill(10): v for k, v in (cfg.get("tracked") or {}).items()}
    index = name_index(db)
    count, errors, any_success = 0, [], False
    with http.client() as client:
        for cik, name in tracked.items():
            try:
                subs = http.sec_get(client, SUBMISSIONS_URL.format(cik=cik)).json()
                for filing in recent_13f(subs, cfg.get("quarters", 2)):
                    acc = filing["accession_no"].replace("-", "")
                    idx = http.sec_get(client, INDEX_URL.format(cik_int=int(cik), acc=acc)).json()
                    doc = info_table_doc(idx, filing["primary_doc"])
                    if not doc:
                        raise RuntimeError(f"no information table in {filing['accession_no']}")
                    xml_text = http.sec_get(client, DOC_URL.format(cik_int=int(cik), acc=acc, doc=doc)).text
                    rows = aggregate(parse_info_table(xml_text), filing["filing_date"])
                    count += upsert_holdings(db, cik, name, filing, rows, index)
                any_success = True
            except Exception as exc:  # noqa: BLE001 - per-fund isolation
                db.rollback()
                logger.warning("13F failed for %s (%s): %s", name, cik, exc)
                errors.append(f"{name}: {exc}")
    if errors and not any_success:
        raise RuntimeError("; ".join(errors[:5]))
    return count
