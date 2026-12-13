from datetime import date, timedelta

from app.models import FactPrice
from app.validation import spearman, t_stat, validate


def test_spearman_and_ties():
    assert abs(spearman([1, 2, 3, 4, 5], [10, 20, 30, 40, 50]) - 1.0) < 1e-12
    assert abs(spearman([1, 2, 3, 4, 5], [5, 4, 3, 2, 1]) + 1.0) < 1e-12
    assert spearman([1, 1, 1, 1, 1], [1, 2, 3, 4, 5]) is None
    assert spearman([1, 2], [1, 2]) is None
    assert t_stat([0.1, 0.1, 0.1]) is None  # no dispersion
    assert t_stat([0.1, 0.2, 0.15, 0.12]) > 2


def _series(db, ticker, drift, n, start):
    d, price, i = start, 100.0, 0
    while i < n:
        if d.weekday() < 5:
            price *= 1 + drift
            db.add(FactPrice(ticker=ticker, date=d, open=price, high=price * 1.01,
                             low=price * 0.99, close=price, volume=1e6))
            i += 1
        d += timedelta(days=1)


def test_persistent_trends_are_detected_by_12_1_momentum(db):
    # each stock keeps its own daily drift forever: past winners keep winning,
    # so 12-1 momentum must rank forward excess returns perfectly
    start = date(2023, 1, 2)
    _series(db, "SPY", 0.0003, 420, start)
    for k in range(12):
        _series(db, f"T{k:02d}", -0.001 + k * 0.0002, 420, start)
    db.commit()
    out = validate(db, [f"T{k:02d}" for k in range(12)], date(2024, 1, 15), date(2024, 8, 30),
                   horizon=21)
    mom = out["factors"]["mom_12_1"]
    assert mom["dates"] >= 3 and mom["mean_ic"] > 0.95
    assert mom["quintile_excess"][4] > mom["quintile_excess"][0]
    assert set(out["untestable"]) == {"insider", "congress", "fundamentals"}
    assert "bands" in out["factors"]["momentum_score"]
