"""SEC EDGAR Form 4 (corporate insider trades) -> fact_insider_trade.

Official and free: filed within 2 business days of the trade. For each
watchlist ticker we resolve its CIK (dim_ticker), pull the company's recent
submissions index from data.sec.gov, and parse the Form 4 XML documents.
"""

import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DimTicker, FactInsiderTrade, SeenFiling
from . import http, targets

logger = logging.getLogger(__name__)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_nodash}/{doc}"

LOOKBACK_DAYS = 180
# Already-seen accessions are skipped before any download, so a generous cap
# costs nothing after the first run and keeps mega-caps' 180 days complete.
MAX_FILINGS_PER_CIK = 250


def recent_form4_filings(
    submissions: dict[str, Any], since: date, limit: int = MAX_FILINGS_PER_CIK
) -> list[dict[str, str]]:
    """Extract recent Form 4 accession numbers + primary docs from a
    data.sec.gov submissions payload."""
    recent = submissions.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    out = []
    for i, form in enumerate(forms):
        if form not in ("4", "4/A"):
            continue
        filing_date = recent["filingDate"][i]
        if datetime.strptime(filing_date, "%Y-%m-%d").date() < since:
            continue
        out.append(
            {
                "accession_no": recent["accessionNumber"][i],
                "primary_doc": recent["primaryDocument"][i],
                "filing_date": filing_date,
                "form": form,
            }
        )
        if len(out) >= limit:
            break
    return out


def doc_candidates(primary_doc: str) -> list[str]:
    """EDGAR's primaryDocument for a Form 4 often points at the XSL-rendered
    HTML view (e.g. 'xslF345X05/wk-form4.xml'), which is not parseable XML.
    The raw ownership XML is the same filename at the accession root, so try
    the basename first."""
    base = primary_doc.rpartition("/")[2]
    return [base] if base == primary_doc else [base, primary_doc]


def list_xml_docs(index_payload: dict[str, Any]) -> list[str]:
    """Fallback: raw .xml documents from an accession's index.json listing."""
    items = index_payload.get("directory", {}).get("item", [])
    return [
        i["name"]
        for i in items
        if i.get("name", "").endswith(".xml") and not i["name"].startswith("xsl")
    ]


def _fetch_form4_rows(
    client: httpx.Client, cik_int: int, accession_nodash: str, filing: dict[str, str]
) -> list[dict[str, Any]]:
    def url_for(doc: str) -> str:
        return ARCHIVES_URL.format(cik_int=cik_int, accession_nodash=accession_nodash, doc=doc)

    candidates = doc_candidates(filing["primary_doc"])
    last_error: Exception | None = None
    for doc in candidates:
        try:
            xml_text = http.sec_get(client, url_for(doc)).text
            return parse_form4_xml(xml_text, filing["accession_no"])
        except (ET.ParseError, httpx.HTTPError) as exc:
            last_error = exc
    # Last resort: scan the accession's file listing for the raw XML doc.
    index_payload = http.sec_get(client, url_for("index.json")).json()
    for doc in list_xml_docs(index_payload):
        if doc in candidates:
            continue
        try:
            xml_text = http.sec_get(client, url_for(doc)).text
            return parse_form4_xml(xml_text, filing["accession_no"])
        except (ET.ParseError, httpx.HTTPError) as exc:
            last_error = exc
    raise RuntimeError(
        f"no parseable Form 4 XML found for {filing['accession_no']}: {last_error}"
    )


def _text(el: ET.Element | None) -> str | None:
    if el is None:
        return None
    # Form 4 wraps most leaf fields in a <value> element.
    value = el.find("value")
    target = value if value is not None else el
    return target.text.strip() if target.text else None


def _float(el: ET.Element | None) -> float | None:
    text = _text(el)
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


def parse_form4_xml(xml_text: str, accession_no: str) -> list[dict[str, Any]]:
    """Parse the non-derivative transactions out of a Form 4 ownership
    document. Returns one row per transaction."""
    root = ET.fromstring(xml_text)
    ticker = _text(root.find("./issuer/issuerTradingSymbol"))
    issuer_cik = _text(root.find("./issuer/issuerCik"))
    # "Transaction made pursuant to a Rule 10b5-1(c) plan" checkbox (2023+
    # forms): pre-scheduled trades carry no timing signal, so scoring can
    # exclude them. Missing element = older form = None (unknown).
    aff_10b51_el = root.find("./aff10b5One")
    is_10b5_1 = (
        _text(aff_10b51_el) in ("1", "true") if aff_10b51_el is not None else None
    )
    owner = root.find("./reportingOwner")
    name = _text(owner.find("./reportingOwnerId/rptOwnerName")) if owner is not None else None
    rel = owner.find("./reportingOwnerRelationship") if owner is not None else None
    is_officer = _text(rel.find("isOfficer")) in ("1", "true") if rel is not None else None
    is_director = _text(rel.find("isDirector")) in ("1", "true") if rel is not None else None
    title = _text(rel.find("officerTitle")) if rel is not None else None

    rows = []
    for idx, tx in enumerate(root.findall("./nonDerivativeTable/nonDerivativeTransaction")):
        tx_date_text = _text(tx.find("./transactionDate"))
        code = _text(tx.find("./transactionCoding/transactionCode"))
        if not tx_date_text or not code:
            continue
        shares = _float(tx.find("./transactionAmounts/transactionShares"))
        price = _float(tx.find("./transactionAmounts/transactionPricePerShare"))
        rows.append(
            {
                "accession_no": accession_no,
                "row_index": idx,
                "cik": issuer_cik.zfill(10) if issuer_cik else None,
                "ticker": (ticker or "").upper(),
                "insider_name": name,
                "insider_title": title,
                "is_officer": is_officer,
                "is_director": is_director,
                "transaction_date": datetime.strptime(tx_date_text, "%Y-%m-%d").date(),
                "code": code,
                "is_10b5_1": is_10b5_1,
                "shares": shares,
                "price": price,
                "value": (shares * price) if shares is not None and price is not None else None,
                "raw": {
                    "accession_no": accession_no,
                    "aff_10b5_one": is_10b5_1,
                    "acquired_disposed": _text(
                        tx.find("./transactionAmounts/transactionAcquiredDisposedCode")
                    ),
                    "security_title": _text(tx.find("./securityTitle")),
                },
            }
        )
    return rows


def _amend_key(row: dict[str, Any]) -> tuple:
    return (row["ticker"], row.get("insider_name"), row["transaction_date"], row["code"])


def upsert_insider_trades(db: Session, rows: list[dict[str, Any]]) -> int:
    """Idempotent on (accession_no, row_index). A 4/A restates the original
    filing: its rows replace the earlier rows of the same insider, date and
    transaction code (and an original arriving after its amendment is
    dropped) — otherwise every amended trade would count twice. Only the
    rows that could collide are queried, never the whole table."""
    if not rows:
        return 0
    accessions = {r["accession_no"] for r in rows}
    existing = {
        (t.accession_no, t.row_index): t
        for t in db.scalars(select(FactInsiderTrade).where(
            FactInsiderTrade.accession_no.in_(accessions)))
    }
    keys = {_amend_key(r) for r in rows}
    tickers = {k[0] for k in keys}
    same_day = [
        t for t in db.scalars(select(FactInsiderTrade).where(
            FactInsiderTrade.ticker.in_(tickers),
            FactInsiderTrade.transaction_date.in_({k[2] for k in keys})))
        if (t.ticker, t.insider_name, t.transaction_date, t.code) in keys
    ]
    count = 0
    for row in rows:
        key = (row["accession_no"], row["row_index"])
        current = existing.get(key)
        if current is not None:
            # backfill provenance on rows ingested before it was recorded
            if current.filing_date is None and row.get("filing_date"):
                current.filing_date = row["filing_date"]
            if current.form is None and row.get("form"):
                current.form = row["form"]
            continue
        k = _amend_key(row)
        others = [t for t in same_day if t.accession_no != row["accession_no"]
                  and (t.ticker, t.insider_name, t.transaction_date, t.code) == k]
        if row.get("form") == "4/A":
            for t in others:
                if t.form != "4/A":
                    db.delete(t)
                    same_day.remove(t)
        elif any(t.form == "4/A" for t in others):
            continue  # the amendment already superseded this original
        obj = FactInsiderTrade(**row)
        db.add(obj)
        existing[key] = obj
        same_day.append(obj)
        count += 1
    db.commit()
    return count


def seen_accessions(db: Session, accessions: list[str]) -> set[str]:
    if not accessions:
        return set()
    return set(db.scalars(select(SeenFiling.accession_no).where(
        SeenFiling.accession_no.in_(accessions))))


def mark_seen(db: Session, accession_no: str, source: str) -> None:
    if db.get(SeenFiling, accession_no) is None:
        db.add(SeenFiling(accession_no=accession_no, source=source))
    db.commit()


def with_filing_meta(rows: list[dict[str, Any]], filing_date: date | None,
                     form: str | None) -> list[dict[str, Any]]:
    for r in rows:
        r["filing_date"] = filing_date
        r["form"] = form
    return rows


def ingest(db: Session) -> int:
    since = date.today() - timedelta(days=LOOKBACK_DAYS)
    # Watchlist + discovery candidates; a CIK from dim_ticker is required, so
    # run the `tickers` ingest at least once first.
    tickers = db.scalars(
        select(DimTicker).where(DimTicker.ticker.in_(targets.target_tickers(db)))
    ).all()
    count = 0
    errors = []
    any_success = False
    with http.client() as client:
        for t in tickers:
            if not t.cik:
                continue
            try:
                submissions = http.sec_get(
                    client, SUBMISSIONS_URL.format(cik=t.cik)
                ).json()
                filings = recent_form4_filings(submissions, since)
                seen = seen_accessions(db, [f["accession_no"] for f in filings])
                filings = [f for f in filings if f["accession_no"] not in seen]
            except Exception as exc:  # noqa: BLE001 - per-ticker isolation
                logger.warning("insider submissions failed for %s: %s", t.ticker, exc)
                errors.append(f"{t.ticker}: {exc}")
                continue
            for filing in filings:
                accession_nodash = filing["accession_no"].replace("-", "")
                try:
                    rows = _fetch_form4_rows(client, int(t.cik), accession_nodash, filing)
                except Exception as exc:  # noqa: BLE001 - per-filing isolation
                    logger.warning(
                        "insider filing %s failed for %s: %s",
                        filing["accession_no"], t.ticker, exc,
                    )
                    errors.append(f"{t.ticker}/{filing['accession_no']}: {exc}")
                    continue
                # Form 4s are filed under the issuer's CIK, so the symbol
                # should match; keep it as a guard anyway.
                rows = [r for r in rows if r["ticker"] == t.ticker]
                filed = datetime.strptime(filing["filing_date"], "%Y-%m-%d").date()
                count += upsert_insider_trades(db, with_filing_meta(rows, filed, filing.get("form")))
                mark_seen(db, filing["accession_no"], "sec_edgar")
                any_success = True
    if errors and not any_success:
        raise RuntimeError("; ".join(errors[:5]))
    return count
