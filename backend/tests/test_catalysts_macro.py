import json
from datetime import date, timedelta
from pathlib import Path

from app.ingestion.filings import describe_items, parse_submissions, upsert_filings
from app.ingestion.macro import parse_csv, upsert_series
from app.models import FactFiling
from app.risk import risk_flags
from app.swing import service
from app.swing.market import regime, sector_strength
from app.swing.setups import evaluate

from .test_swing import END, cfg, seed_market, seed_stock, weekdays

FIX = Path(__file__).parent / "fixtures"


def test_parse_submissions_keeps_8k_items_and_periodic_reports():
    payload = json.loads((FIX / "submissions_sample.json").read_text())
    rows = parse_submissions(payload, "AAPL", date(2026, 1, 1))
    assert [r["form"] for r in rows] == ["8-K", "8-K", "10-Q"]  # Form 4 + old 10-K dropped
    earnings = rows[0]
    assert earnings["items"] == "2.02,9.01" and earnings["cik"] == "0000320193"
    assert earnings["url"].endswith("/320193/000032019326000101/aapl-20260731.htm")
    assert earnings["raw"]["acceptanceDateTime"].startswith("2026-07-31")


def test_describe_items_flags_restatement_and_skips_exhibits():
    items = describe_items("4.02,5.02,9.01")
    assert [i["code"] for i in items] == ["4.02", "5.02"]
    assert items[0]["polarity"] == -1 and items[0]["kind"] == "serious"
    assert describe_items(None) == []


def test_upsert_filings_idempotent(db):
    payload = json.loads((FIX / "submissions_sample.json").read_text())
    rows = parse_submissions(payload, "AAPL", date(2026, 1, 1))
    assert upsert_filings(db, rows) == 3
    assert upsert_filings(db, rows) == 0


def test_fred_csv_skips_missing_values(db):
    rows = parse_csv((FIX / "fred_vix_sample.csv").read_text(), "VIXCLS")
    assert [(r["date"].isoformat(), r["value"]) for r in rows] == [
        ("2026-06-26", 14.2), ("2026-06-30", 15.8)]
    assert upsert_series(db, "VIXCLS", rows) == 2
    assert upsert_series(db, "VIXCLS", rows) == 0


def _macro(oas_start, oas_end, vix):
    days = weekdays(100)
    step = (oas_end - oas_start) / (len(days) - 1)
    return {
        "BAMLH0A0HYM2": [(d, oas_start + i * step) for i, d in enumerate(days)],
        "VIXCLS": [(d, vix) for d in days],
    }


def test_macro_votes_join_the_regime(db):
    seed_market(db, 0.001)
    book, _ = service.load(db, cfg(), [])
    calm = regime(book, cfg(), END, macro=_macro(4.0, 3.5, 13.0))
    sig = {s["id"]: s for s in calm["signals"]}
    assert sig["credit"]["direction"] == 1 and sig["vix"]["direction"] == 1
    assert sig["vix"]["source"] == "FRED VIXCLS"
    stress = regime(book, cfg(), END, macro=_macro(3.5, 4.5, 32.0))
    sig = {s["id"]: s for s in stress["signals"]}
    assert sig["credit"]["direction"] == -1 and sig["vix"]["direction"] == -1
    assert stress["points"] == calm["points"] - 4


def test_macro_is_point_in_time(db):
    seed_market(db, 0.001)
    book, _ = service.load(db, cfg(), [])
    macro = {"VIXCLS": [(END, 40.0)]}  # published the next day: not knowable on END
    r = regime(book, cfg(), END, macro=macro)
    assert {s["id"]: s for s in r["signals"]}["vix"]["direction"] is None


def _setup(db, filings, trend=0.003):
    seed_market(db, 0.001)
    seed_stock(db, trend=trend)
    upsert_filings(db, filings)
    c = cfg(min_net_support=1)
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    return evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)


def _filing(acc, days_ago, items, form="8-K"):
    d = END - timedelta(days=days_ago)
    return {"accession_no": acc, "ticker": "AAA", "cik": None, "form": form, "filing_date": d,
            "report_date": d, "items": items, "primary_doc": None, "url": None, "raw": {}}


def test_red_flag_8k_votes_against_a_long(db):
    s = _setup(db, [_filing("a-1", 5, "4.02")])
    cat = {x["category"]: x for x in s["signals"]}["catalyst"]
    assert cat["direction"] == -1 and cat["stance"] == "con"
    assert "restatement" in cat["label"] and cat["source"].endswith("4.02")


def test_earnings_reaction_votes_its_direction(db):
    s = _setup(db, [_filing("a-2", 14, "2.02,9.01")])
    cat = {x["category"]: x for x in s["signals"]}["catalyst"]
    # the fixture path barely moves day to day: no vote, but measured
    assert cat["direction"] == 0 and cat["value"] is not None


def test_future_filings_are_invisible(db):
    s = _setup(db, [_filing("a-3", -2, "4.02")])  # filed after END
    cat = {x["category"]: x for x in s["signals"]}["catalyst"]
    # the red flag is not seen; with no filing known yet the category is
    # missing (not ingested that far back), never a vote
    assert cat["direction"] is None


def test_risk_flag_from_8k(db):
    upsert_filings(db, [_filing("a-4", 5, "3.01,9.01")])
    flags = risk_flags(db, "AAA", today=END)
    flag = next(f for f in flags if f["id"] == "8k_3_01")
    assert flag["severity"] == "serious" and "Delisting" in flag["label"]
