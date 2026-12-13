import json
from datetime import date, timedelta
from pathlib import Path

from app.ingestion.contracts import parse_results, recipient_query, request_body, upsert_contracts
from app.models import FactFundamentals
from app.swing import service
from app.swing.market import regime, sector_strength
from app.swing.setups import evaluate

from .test_swing import END, cfg, seed_market, seed_stock

FIX = Path(__file__).parent / "fixtures"


def test_recipient_query_strips_legal_suffixes():
    assert recipient_query("Palantir Technologies Inc.") == "Palantir Technologies"
    assert recipient_query("Lockheed Martin Corporation") == "Lockheed Martin"
    assert recipient_query("Alphabet Inc. Class A") == "Alphabet"
    assert recipient_query(None) is None


def test_request_body_targets_contracts_only():
    body = request_body("Palantir", date(2026, 1, 1), date(2026, 6, 30))
    assert body["filters"]["award_type_codes"] == ["A", "B", "C", "D"]
    assert body["filters"]["recipient_search_text"] == ["Palantir"]
    assert body["sort"] == "Award Amount"


def test_parse_keeps_matching_recipients_only(db):
    payload = json.loads((FIX / "usaspending_sample.json").read_text())
    rows = parse_results(payload, "PLTR", "Palantir Technologies")
    assert [r["recipient_name"] for r in rows] == ["PALANTIR USG INC", "PALANTIR TECHNOLOGIES INC."]
    assert rows[0]["amount"] == 41250000.0 and rows[0]["start_date"] == date(2026, 6, 10)
    assert rows[0]["raw"]["matched_query"] == "Palantir Technologies"
    assert upsert_contracts(db, rows) == 2 and upsert_contracts(db, rows) == 0


def _contract_signal(db, amount, mcap):
    seed_market(db, 0.001)
    seed_stock(db)
    upsert_contracts(db, [{
        "award_id": "CONT_AWD_T1", "ticker": "AAA", "recipient_name": "AAA INC", "amount": amount,
        "start_date": END - timedelta(days=10), "end_date": None, "agency": "Department of Defense",
        "sub_agency": None, "description": "x", "raw": {}}])
    db.add(FactFundamentals(ticker="AAA", as_of=END - timedelta(days=1), market_cap=mcap))
    db.commit()
    c = cfg(min_net_support=1)
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    s = evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)
    return {x["category"]: x for x in s["signals"]}["contracts"]


def test_material_contract_votes_bullish(db):
    sig = _contract_signal(db, 30e6, 1e9)  # 3% of market cap
    assert sig["direction"] == 1 and sig["stance"] == "pro" and "Department of Defense" in sig["detail"]


def test_small_contract_is_neutral(db):
    sig = _contract_signal(db, 1e6, 1e10)
    assert sig["direction"] == 0


def test_contracts_missing_when_never_ingested(db):
    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg()
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    s = evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)
    assert "contracts" in s["missing"]


def test_contract_coverage_starts_at_the_ingest_window_not_the_oldest_award(db):
    from datetime import date, timedelta

    from app.models import FactContract
    from app.swing.setups import Context

    db.add(FactContract(award_id="old", ticker="LMT", amount=1e6, start_date=date(2020, 8, 26)))
    db.commit()
    since = Context.load(db, ["LMT"]).since["contracts"]
    assert since > date(2024, 1, 1)
    assert abs((date.today() - timedelta(days=365) - since).days) <= 1
