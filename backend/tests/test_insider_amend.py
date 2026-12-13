from datetime import date

from sqlalchemy import select

from app.ingestion.insider import upsert_insider_trades, with_filing_meta
from app.models import FactInsiderTrade
from app.swing.setups import public_by


def row(acc, idx=0, shares=1000.0, insider="Doe Jane"):
    return {"accession_no": acc, "row_index": idx, "cik": "1", "ticker": "ABC",
            "insider_name": insider, "insider_title": "CFO", "is_officer": True,
            "is_director": False, "transaction_date": date(2026, 11, 2), "code": "P",
            "is_10b5_1": False, "shares": shares, "price": 10.0, "value": shares * 10.0,
            "raw": {}}


def trades(db):
    return db.scalars(select(FactInsiderTrade).order_by(FactInsiderTrade.accession_no)).all()


def test_amendment_replaces_original(db):
    upsert_insider_trades(db, with_filing_meta([row("A-1")], date(2026, 11, 3), "4"))
    upsert_insider_trades(db, with_filing_meta([row("A-2", shares=1200.0)], date(2026, 11, 9), "4/A"))
    got = trades(db)
    assert [(t.accession_no, t.shares) for t in got] == [("A-2", 1200.0)]


def test_original_after_amendment_is_dropped(db):
    # EDGAR lists newest first: the 4/A is often ingested before its original
    upsert_insider_trades(db, with_filing_meta([row("A-2", shares=1200.0)], date(2026, 11, 9), "4/A"))
    assert upsert_insider_trades(db, with_filing_meta([row("A-1")], date(2026, 11, 3), "4")) == 0
    assert [t.accession_no for t in trades(db)] == ["A-2"]


def test_other_insiders_and_rows_untouched(db):
    upsert_insider_trades(db, with_filing_meta([row("A-1"), row("A-1", 1)], date(2026, 11, 3), "4"))
    upsert_insider_trades(db, with_filing_meta([row("B-1", insider="Roe Rick")], date(2026, 11, 3), "4"))
    assert len(trades(db)) == 3


def test_reingest_backfills_filing_meta(db):
    upsert_insider_trades(db, [row("A-1")])  # legacy row: no filing date / form
    assert upsert_insider_trades(db, with_filing_meta([row("A-1")], date(2026, 11, 4), "4")) == 0
    t = trades(db)[0]
    assert t.filing_date == date(2026, 11, 4) and t.form == "4"
    assert public_by(t) == date(2026, 11, 4)


def test_seen_accessions_skip_refetch(db):
    from app.ingestion.insider import mark_seen, seen_accessions

    mark_seen(db, "A-1", "sec_edgar")
    mark_seen(db, "A-1", "sec_edgar")  # idempotent
    assert seen_accessions(db, ["A-1", "A-2"]) == {"A-1"}
