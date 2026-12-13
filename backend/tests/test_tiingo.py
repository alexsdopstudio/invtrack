import json
from datetime import date
from pathlib import Path

from app.dataquality import cross_source_issues
from app.ingestion import tiingo
from app.swing.bars import Bar

FIX = Path(__file__).parent / "fixtures"


def _bar(d, close):
    return Bar(date=d, open=close, high=close, low=close, close=close, volume=1e6)


def test_parse_prices_fixture():
    rows = tiingo.parse_prices(json.loads((FIX / "tiingo_prices_sample.json").read_text()))
    assert [r["date"] for r in rows] == [date(2026, 12, 9), date(2026, 12, 10)]
    assert rows[1]["adj_close"] == 183.2


def test_upsert_idempotent(db):
    rows = tiingo.parse_prices(json.loads((FIX / "tiingo_prices_sample.json").read_text()))
    assert tiingo.upsert_alt(db, "AAPL", rows) == 2
    assert tiingo.upsert_alt(db, "AAPL", rows) == 0


def test_disabled_without_key(db, monkeypatch):
    monkeypatch.setattr(tiingo, "enabled", lambda: False)
    assert tiingo.ingest(db) == 0  # no network, no error


def test_cross_source_flags_only_real_disagreement():
    bars = [_bar(date(2026, 12, 9), 180.6), _bar(date(2026, 12, 10), 191.0)]
    alt = {date(2026, 12, 9): 180.5, date(2026, 12, 10): 183.2}
    issues = cross_source_issues(bars, alt, 0.02)
    assert len(issues) == 1 and issues[0]["id"] == "source_disagreement"
    assert issues[0]["severity"] == "warning" and "1 day(s)" in issues[0]["detail"]
    assert cross_source_issues(bars[:1], alt, 0.02) == []
