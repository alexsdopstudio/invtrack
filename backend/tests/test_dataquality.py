from datetime import date, timedelta

from app.dataquality import bar_issues, earnings_calendar_issues, gate_issues
from app.models import FactFiling, FactFundamentals
from app.swing import service
from app.swing.bars import Bar
from app.swing.market import regime, sector_strength
from app.swing.setups import evaluate

from .test_swing import END, cfg, seed_market, seed_stock

D0 = date(2026, 6, 1)


def bars(closes, start=D0, step=1, volume=1e6):
    return [Bar(start + timedelta(days=i * step), c, c * 1.01, c * 0.99, c, volume)
            for i, c in enumerate(closes)]


def ids(issues):
    return {i["id"] for i in issues}


def test_clean_series_has_no_issues():
    assert bar_issues(bars([100, 101, 100.5, 102])) == []


def test_unadjusted_split_is_an_error():
    issues = bar_issues(bars([100, 101, 50.4, 51]))
    assert "split_like_jump" in ids(issues)
    assert gate_issues(bars([100, 101, 50.4, 51]))[0]["severity"] == "error"


def test_big_non_split_jump_only_warns():
    issues = bar_issues(bars([100, 135, 136]))
    assert ids(issues) == {"price_jump"} and issues[0]["severity"] == "warning"


def test_bad_ohlc_gap_zero_volume_and_stale():
    bad = [Bar(D0, 10, 9, 11, 10, 1e6)]  # high < low
    assert "bad_ohlc" in ids(bar_issues(bad))
    assert "gap" in ids(bar_issues(bars([100, 100.5], step=9)))
    assert "zero_volume" in ids(bar_issues(bars([100, 100, 100, 100], volume=0)))
    stale = bar_issues(bars([100, 100.5]), reference_date=D0 + timedelta(days=20))
    assert "stale_prices" in ids(stale)


def test_earnings_calendar_vs_8k(db):
    db.add(FactFundamentals(ticker="AAA", as_of=date(2026, 4, 1), next_earnings_date=date(2026, 4, 20)))
    db.add(FactFiling(accession_no="x-1", ticker="AAA", form="8-K", filing_date=date(2026, 4, 28),
                      items="2.02,9.01"))
    db.commit()
    assert "earnings_date_mismatch" in ids(earnings_calendar_issues(db, "AAA"))


def test_swing_refuses_tickers_with_data_errors(db):
    seed_market(db, 0.001)
    seed_stock(db)
    from app.models import FactPrice

    last = db.query(FactPrice).filter_by(ticker="AAA").order_by(FactPrice.date.desc()).first()
    last.close, last.high, last.low, last.open = last.close / 2, last.close / 2 * 1.01, last.close / 2 * 0.99, last.close / 2
    db.commit()
    c = cfg()
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    s = evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)
    assert s["status"] == "data_quality" and "split" in s["reason"]
