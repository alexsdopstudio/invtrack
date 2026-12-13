import json
from datetime import date
from pathlib import Path

import pytest

from app.config import get_scoring_config
from app.fundamentals_pit import Fact, PitCompany, quarters, score, ttm, visible
from app.ingestion.xbrl import actions_from_frame, parse_companyfacts, store
from app.models import FactXbrl

FIXTURE = Path(__file__).parent / "fixtures" / "companyfacts_aapl_trimmed.json"


def _aapl(db, closes=None, dividends=(), splits=()):
    rows = parse_companyfacts(json.loads(FIXTURE.read_text()), date(2015, 1, 1))
    store(db, "AAPL", rows)
    c = PitCompany.load(db, "AAPL", closes=closes or [])
    c.dividends, c.splits = list(dividends), list(splits)
    return c


def test_parse_drops_repeated_comparatives_keeps_first_filing(db):
    rows = parse_companyfacts(json.loads(FIXTURE.read_text()), date(2015, 1, 1))
    fy22 = [r for r in rows if r["tag"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            and r["period_end"] == date(2022, 9, 24) and r["days"] > 300]
    # reported in the FY22 10-K and repeated as a comparative in FY23: stored once
    assert len(fy22) == 1
    assert fy22[0]["filed"] == date(2022, 10, 28)
    assert fy22[0]["value"] == 394_328_000_000


def test_nothing_filed_on_or_after_the_date_is_visible(db):
    c = _aapl(db)
    rev = c.series["RevenueFromContractWithCustomerExcludingAssessedTax"]
    # FY22 10-K was filed 2022-10-28: invisible that day, visible the next
    assert all(f.end < date(2022, 9, 24) for f in visible(rev, date(2022, 10, 28)).values() if f.days > 300)
    assert any(f.end == date(2022, 9, 24) for f in visible(rev, date(2022, 10, 29)).values())


def test_ttm_revenue_and_growth_match_the_10k(db):
    c = _aapl(db)
    m = c.metrics(date(2022, 11, 1))
    # FY22 revenue 394.328B vs FY21 365.817B
    assert m["revenue_growth_yoy"] == pytest.approx(394.328 / 365.817 - 1, abs=1e-4)
    assert m["latest_period_end"] == date(2022, 9, 24)


def test_cash_flow_quarters_are_derived_from_year_to_date(db):
    c = _aapl(db)
    ocf = visible(c.series["NetCashProvidedByUsedInOperatingActivities"], date(2022, 11, 1))
    qs = quarters(ocf)
    # 10-Qs report cash flow only YTD: Q2..Q4 exist only as differences
    assert len(qs) >= 4
    got = ttm(ocf, date(2022, 11, 1))
    assert got is not None and got[0] == pytest.approx(122_151_000_000)  # FY22 operating cash flow


def test_stale_filings_give_no_ttm():
    facts = {(date(2020, 1, 1), date(2020, 3, 31)): Fact(date(2020, 1, 1), date(2020, 3, 31), 91, 10.0, date(2020, 5, 1))}
    assert ttm(facts, date(2022, 1, 1)) is None


def test_restatement_replaces_value_only_after_its_filing_date():
    q = lambda start, end, v, filed: Fact(start, end, (end - start).days + 1, v, filed)
    facts = [q(date(2021, 1, 1), date(2021, 3, 31), 100.0, date(2021, 5, 1)),
             q(date(2021, 1, 1), date(2021, 3, 31), 80.0, date(2021, 9, 1))]  # restated down
    assert visible(facts, date(2021, 8, 1))[(date(2021, 1, 1), date(2021, 3, 31))].value == 100.0
    assert visible(facts, date(2021, 9, 2))[(date(2021, 1, 1), date(2021, 3, 31))].value == 80.0


def test_market_cap_puts_old_share_counts_on_todays_split_basis(db):
    c = _aapl(db, closes=[(date(2020, 1, 31), 75.0)], splits=[(date(2020, 8, 31), 4.0)])
    sh, end = c.shares(date(2020, 2, 1))
    # the Q1 FY20 10-Q cover reported ~4.4B pre-split shares -> ~17.5B today
    assert 17e9 < sh < 18e9
    assert c.market_cap(date(2020, 2, 1)) == pytest.approx(sh * 75.0)


def test_split_only_close_undoes_dividend_adjustment():
    # adjusted series: 99 before the 1.00 ex-date, 100 after (factor 0.99)
    closes = [(date(2024, 1, 1), 99.0), (date(2024, 1, 2), 100.0)]
    c = PitCompany("X", {}, closes, dividends=[(date(2024, 1, 2), 1.0)])
    assert c.split_only_close(date(2024, 1, 1)) == pytest.approx(100.0)
    assert c.split_only_close(date(2024, 1, 2)) == pytest.approx(100.0)


def test_pe_and_score_mirror_live_rules(db):
    c = _aapl(db, closes=[(date(2022, 11, 1), 150.0)])
    m = c.metrics(date(2022, 11, 2))
    assert 20 < m["pe"] < 30  # AAPL traded ~25x trailing earnings in late 2022
    cfg = get_scoring_config()
    s = score(m, cfg)
    assert s is not None and set(s["metrics"]) >= {"revenue_growth_yoy", "operating_margin", "pe"}
    loser = score({"pe": None, "loss_making": True, "operating_margin": -0.1}, cfg)
    assert loser["metrics"]["pe"]["band"] == "poor"
    neg = score({"debt_to_equity": -3.0, "negative_equity": True}, cfg)
    assert neg["metrics"]["debt_to_equity"]["band"] == "poor"


def test_store_replaces_rows_per_ticker(db):
    rows = parse_companyfacts(json.loads(FIXTURE.read_text()), date(2015, 1, 1))
    store(db, "AAPL", rows)
    store(db, "AAPL", rows)
    assert db.query(FactXbrl).count() == len(rows)


def test_actions_from_frame():
    import pandas as pd
    frame = pd.DataFrame({"Dividends": [0.24, 0.0], "Stock Splits": [0.0, 4.0]},
                         index=pd.to_datetime(["2024-02-09", "2020-08-31"]))
    acts = actions_from_frame(frame)
    assert {"date": date(2024, 2, 9), "kind": "dividend", "value": 0.24} in acts
    assert {"date": date(2020, 8, 31), "kind": "split", "value": 4.0} in acts
