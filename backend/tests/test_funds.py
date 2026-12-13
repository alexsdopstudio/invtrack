from datetime import date
from pathlib import Path

from app.funds import classify, fund_changes, ticker_funds
from app.ingestion.funds import (
    aggregate,
    info_table_doc,
    map_ticker,
    name_index,
    parse_info_table,
    recent_13f,
    upsert_holdings,
)
from app.models import DimTicker

FIX = Path(__file__).parent / "fixtures"


def test_parse_and_aggregate_info_table():
    rows = parse_info_table((FIX / "13f_infotable_sample.xml").read_text())
    assert len(rows) == 4
    assert rows[1]["value"] == 2_000_000_000  # thousands separators handled
    assert rows[3]["put_call"] == "PUT"
    agg = aggregate(rows, date(2026, 11, 14))
    apple = next(a for a in agg if a["cusip"] == "037833100" and not a["put_call"])
    assert apple["shares"] == 310_000_000 and apple["value"] == 62_000_000_000
    assert len(agg) == 3


def test_pre_2023_values_are_thousands():
    rows = parse_info_table((FIX / "13f_infotable_sample.xml").read_text())
    agg = aggregate(rows, date(2022, 11, 14))
    oxy = next(a for a in agg if a["cusip"] == "674599105")
    assert oxy["value"] == 13_000_000_000 * 1000


def test_recent_13f_picks_latest_originals_per_period():
    subs = {"filings": {"recent": {
        "form": ["13F-HR", "13F-HR/A", "13F-HR", "4", "13F-HR"],
        "accessionNumber": ["a3", "a2x", "a2", "x", "a1"],
        "filingDate": ["2026-11-14", "2026-09-01", "2026-08-14", "2026-08-01", "2026-05-15"],
        "reportDate": ["2026-09-30", "2026-06-30", "2026-06-30", "", "2026-03-31"],
        "primaryDocument": ["p.xml"] * 5,
    }}}
    got = recent_13f(subs, 2)
    assert [f["accession_no"] for f in got] == ["a3", "a2"]


def test_info_table_doc_skips_primary():
    idx = {"directory": {"item": [{"name": "primary_doc.xml"}, {"name": "0001-index.html"},
                                  {"name": "46994.xml"}]}}
    assert info_table_doc(idx, "xslForm13F_X02/primary_doc.xml") == "46994.xml"


def test_name_mapping_exact_only(db):
    db.add_all([DimTicker(ticker="AAPL", cik="0000320193", name="Apple Inc."),
                DimTicker(ticker="NVDA", cik="0001045810", name="NVIDIA CORP")])
    db.commit()
    idx = name_index(db)
    assert map_ticker("APPLE INC", idx) == "AAPL"
    assert map_ticker("NVIDIA CORPORATION", idx) == "NVDA"
    assert map_ticker("OCCIDENTAL PETE CORP", idx) is None  # never guessed


def test_classify():
    assert classify(100, None, 0.1) == "new"
    assert classify(None, 100, 0.1) == "exited"
    assert classify(120, 100, 0.1) == "added"
    assert classify(80, 100, 0.1) == "reduced"
    assert classify(105, 100, 0.1) == "held"


def _pos(cusip, issuer, shares, value):
    return {"cusip": cusip, "issuer": issuer, "title_class": "COM", "value": value,
            "shares": shares, "put_call": ""}


def test_fund_changes_quarter_over_quarter(db):
    db.add(DimTicker(ticker="AAPL", cik="0000320193", name="Apple Inc."))
    db.commit()
    idx = name_index(db)
    q2 = {"accession_no": "q2", "period": date(2026, 6, 30), "filing_date": date(2026, 8, 14)}
    q3 = {"accession_no": "q3", "period": date(2026, 9, 30), "filing_date": date(2026, 11, 14)}
    upsert_holdings(db, "0000000001", "Fund", q2,
                    [_pos("A", "APPLE INC", 100, 1000), _pos("B", "OLD CO", 50, 500)], idx)
    upsert_holdings(db, "0000000001", "Fund", q3,
                    [_pos("A", "APPLE INC", 60, 700), _pos("C", "NEW CO", 10, 300)], idx)
    assert upsert_holdings(db, "0000000001", "Fund", q3, [_pos("A", "X", 1, 1)], idx) == 0  # idempotent
    f = fund_changes(db)[0]
    kinds = {p["cusip"]: p["change"] for p in f["positions"]}
    assert kinds == {"A": "reduced", "B": "exited", "C": "new"}
    assert f["total_value"] == 1000
    # point-in-time: before q3 was public only q2 is known
    early = fund_changes(db, as_of=date(2026, 10, 1))[0]
    assert early["period"] == date(2026, 6, 30)
    assert ticker_funds(db, "aapl")[0]["change"] == "reduced"
