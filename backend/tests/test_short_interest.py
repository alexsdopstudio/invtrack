from datetime import date

from app.ingestion.fundamentals import snapshot_from_info
from app.models import FactFundamentals
from app.risk import risk_flags
from app.swing import service
from app.swing.market import regime, sector_strength
from app.swing.setups import evaluate

from .test_swing import END, cfg, seed_market, seed_stock


def test_snapshot_captures_short_interest():
    snap = snapshot_from_info({
        "sharesShort": 1.2e7, "shortPercentOfFloat": 0.083, "shortRatio": 3.4,
        "dateShortInterest": 1782777600,  # 2026-06-30 UTC
    })
    assert snap["short_pct_float"] == 0.083 and snap["days_to_cover"] == 3.4
    assert snap["short_interest_date"] == date(2026, 6, 30)
    assert snap["raw"]["shortRatio"] == 3.4


def test_bad_short_interest_date_is_ignored():
    assert snapshot_from_info({"dateShortInterest": "nope"})["short_interest_date"] is None


def _evaluate(db, pct, dtc, trend):
    seed_market(db, -0.002)  # defensive: shorts allowed
    seed_stock(db, trend=trend, sector="Healthcare")
    db.add(FactFundamentals(ticker="AAA", as_of=END, short_pct_float=pct, days_to_cover=dtc))
    db.commit()
    c = cfg(min_net_support=1)
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    return evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)


def test_short_skips_squeeze_candidates(db):
    s = _evaluate(db, 0.25, 9.0, -0.003)
    assert s["side"] == "short" and s["status"] == "squeeze_risk"
    assert s["warnings"][0]["id"] == "short_squeeze"


def test_crowded_short_only_warns(db):
    s = _evaluate(db, 0.12, 2.0, -0.003)
    assert s["status"] != "squeeze_risk"
    assert any(w["id"] == "crowded_short" for w in s.get("warnings", []))


def test_risk_flag_crowded_short(db):
    db.add(FactFundamentals(ticker="ZZZ", as_of=date.today(), short_pct_float=0.18, days_to_cover=4.0))
    db.commit()
    flag = next(f for f in risk_flags(db, "ZZZ") if f["id"] == "crowded_short")
    assert "18%" in flag["detail"]
