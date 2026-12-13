from datetime import date, timedelta

from app.models import FactFundamentals, FactInsiderTrade, FactPrice
from app.risk import risk_flags

TODAY = date.today()


def _flag_ids(flags):
    return {f["id"] for f in flags}


def test_clean_ticker_has_no_flags(db):
    assert risk_flags(db, "NVDA", TODAY) == []


def _sales(db, names, value=150000.0, plan=False):
    for i, name in enumerate(names):
        db.add(
            FactInsiderTrade(
                accession_no=f"a-{name}-{plan}", row_index=0, ticker="NVDA",
                insider_name=name,
                transaction_date=TODAY - timedelta(days=5 + i),
                code="S", shares=1000, price=value / 1000, value=value, is_10b5_1=plan,
            )
        )
    db.commit()


def _cluster(db):
    return [f for f in risk_flags(db, "NVDA", TODAY) if f["id"] == "insider_selling_cluster"]


def test_insider_selling_cluster(db):
    _sales(db, ["Alice", "Bob"])  # 2 discretionary sellers, $300k
    (flag,) = _cluster(db)
    assert flag["severity"] == "warning"


def test_planned_10b5_1_sales_never_flag(db):
    _sales(db, ["Alice", "Bob", "Carol", "Dan"], value=5_000_000.0, plan=True)
    assert _cluster(db) == []


def test_small_discretionary_sales_do_not_flag(db):
    _sales(db, ["Alice", "Bob"], value=50000.0)  # $100k total < $250k floor
    assert _cluster(db) == []


def test_many_discretionary_sellers_is_serious(db):
    _sales(db, ["Alice", "Bob", "Carol"])
    _sales(db, ["Dan"], plan=True)
    (flag,) = _cluster(db)
    assert flag["severity"] == "serious" and "1 planned sale(s) excluded" in flag["detail"]


def test_downtrend_and_drawdown_flags(db):
    closes = [200 - i * 0.5 for i in range(260)]  # long steady decline, ~65% drawdown
    for i, close in enumerate(closes):
        db.add(
            FactPrice(
                ticker="NVDA",
                date=TODAY - timedelta(days=len(closes) - i),
                open=close, high=close, low=close, close=close, volume=1e6,
            )
        )
    db.commit()
    ids = _flag_ids(risk_flags(db, "NVDA", TODAY))
    assert "below_200dma" in ids
    assert "deep_drawdown" in ids


def test_short_cash_runway_flag(db):
    db.add(
        FactFundamentals(
            ticker="NVDA", as_of=TODAY,
            total_cash=1.0e8, quarterly_operating_cashflow=-5.0e7,  # 2 quarters
        )
    )
    db.commit()
    ids = _flag_ids(risk_flags(db, "NVDA", TODAY))
    assert "short_cash_runway" in ids


def test_cash_generative_company_not_flagged(db):
    db.add(
        FactFundamentals(
            ticker="NVDA", as_of=TODAY,
            total_cash=1.0e8, quarterly_operating_cashflow=5.0e7,
        )
    )
    db.commit()
    assert "short_cash_runway" not in _flag_ids(risk_flags(db, "NVDA", TODAY))
