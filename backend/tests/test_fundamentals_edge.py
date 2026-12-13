from datetime import date

from app.config import get_scoring_config
from app.models import FactFundamentals
from app.scoring import fundamentals


def snap(db, **kw):
    base = dict(ticker="ZZZ", as_of=date(2026, 12, 1), revenue_growth_yoy=0.15,
                operating_margin=0.20, debt_to_equity=0.4, pe=12.0)
    base.update(kw)
    db.add(FactFundamentals(**base))
    db.commit()
    return fundamentals.compute(db, "ZZZ", get_scoring_config(), date(2026, 12, 2))


def test_negative_equity_is_poor_not_excellent(db):
    r = snap(db, debt_to_equity=-1.5)
    m = r["inputs"]["metrics"]["debt_to_equity"]
    assert m["band"] == "poor" and m["note"] == "negative equity"


def test_loss_maker_gets_poor_pe_instead_of_skipping(db):
    r = snap(db, pe=None, operating_margin=-0.10, raw={"trailingEps": -1.2})
    m = r["inputs"]["metrics"]["pe"]
    assert m["band"] == "poor" and "loss-making" in m["note"]
    assert r["inputs"]["metrics_used"] == 4


def test_missing_pe_with_profits_stays_missing(db):
    r = snap(db, pe=None, raw={"trailingEps": 2.0})
    assert r["inputs"]["metrics"]["pe"]["band"] is None
    assert r["inputs"]["metrics_used"] == 3
