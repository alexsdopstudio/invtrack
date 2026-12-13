import copy
from datetime import date, timedelta

from app.config import get_scoring_config
from app.models import DimTicker, FactFundamentals, FactPrice, SwingIdea, WatchlistItem
from app.swing import ideas, service
from app.swing.bars import Bar, BarBook
from app.swing.market import regime, sector_strength
from app.swing.setups import Context, build_plan, evaluate

END = date(2026, 6, 30)  # a Tuesday


def cfg(**swing_overrides):
    c = copy.deepcopy(get_scoring_config())
    c["swing"].update(swing_overrides)
    # three sectors keep fixtures small
    c["swing"]["sector_etfs"] = {"Technology": "XLK", "Healthcare": "XLV", "Energy": "XLE"}
    return c


def weekdays(n: int, end: date = END) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def path(n: int, start: float, daily: float, wiggle: float = 0.0) -> list[float]:
    closes, p = [], start
    for i in range(n):
        p *= 1 + daily + (wiggle if i % 2 else -wiggle)
        closes.append(round(p, 4))
    return closes


def add_prices(db, ticker: str, closes: list[float], end: date = END, spread: float = 0.01,
               volume: float = 1e7) -> None:
    for d, c in zip(weekdays(len(closes), end), closes):
        db.add(FactPrice(ticker=ticker, date=d, open=c, high=c * (1 + spread),
                         low=c * (1 - spread), close=c, volume=volume))
    db.commit()


def bars_from(closes: list[float], start: date, spread: float = 0.01,
              first_open: float | None = None) -> list[Bar]:
    days = []
    d = start
    while len(days) < len(closes):
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    # open at the previous close: no gaps unless a test builds one explicitly
    opens = [closes[0] if first_open is None else first_open, *closes[:-1]]
    return [Bar(d, o, max(o, c) * (1 + spread), min(o, c) * (1 - spread), c, 1e7)
            for d, o, c in zip(days, opens, closes)]


def seed_market(db, trend: float) -> None:
    """SPY + three sector ETFs, all trending the same way; XLK strongest."""
    add_prices(db, "SPY", path(260, 400, trend, 0.002))
    add_prices(db, "XLK", path(260, 100, trend + 0.001, 0.002))
    add_prices(db, "XLV", path(260, 100, trend - 0.001, 0.002))
    add_prices(db, "XLE", path(260, 100, trend, 0.002))


# --- sizing -------------------------------------------------------------------


def test_long_plan_levels_and_size():
    plan = build_plan("long", 100.0, 2.0, 1.0, cfg())
    assert plan["stop"] == 96.0 and plan["target"] == 108.0
    # 10,000 x 1% = 100 risk budget / 4 per share = 25 shares = 2,500 (= 25% cap)
    assert plan["shares"] == 25 and plan["risk_amount"] == 100.0
    assert plan["sizing"]["capped_by_max_position"] is False


def test_short_plan_is_smaller_and_capped():
    plan = build_plan("short", 100.0, 2.0, 1.0, cfg())
    assert plan["stop"] == 104.0 and plan["target"] == 92.0
    # budget 10,000 x 1% x 0.5 = 50 -> 12 shares, but the 10% cap allows 10
    assert plan["shares"] == 10 and plan["sizing"]["capped_by_max_position"] is True


def test_regime_multiplier_scales_risk():
    half = build_plan("long", 100.0, 2.0, 0.5, cfg())
    assert half["shares"] == 12  # floor(50 / 4)


# --- outcomes -----------------------------------------------------------------


def make_idea(side="long", entry=100.0, stop=96.0, target=108.0, created=date(2026, 6, 1)):
    return SwingIdea(ticker="T", side=side, entry=entry, stop=stop, target=target,
                     risk_per_share=abs(entry - stop), created_on=created)


def book_after(closes_after: list[float], spread=0.01, history_close=100.0, history_n=60,
               first_open=100.0):
    hist = bars_from([history_close] * history_n, date(2026, 3, 9), spread)
    # history ends before 2026-06-01; idea bars start the day after creation,
    # and the fill is that first bar's open (100 = the plan's entry by default)
    hist = [b for b in hist if b.date <= date(2026, 6, 1)]
    after = bars_from(closes_after, date(2026, 6, 2), spread, first_open=first_open)
    return BarBook({"T": hist + after})


def test_target_hit():
    g = ideas.grade(make_idea(), book_after([102, 105, 109]), date(2026, 7, 1), 20, 50)
    assert g["status"] == "target" and g["exit_price"] == 108.0 and g["r_multiple"] == 2.0
    assert g["fill_price"] == 100.0 and g["fill_date"] == date(2026, 6, 2)


def test_fill_is_next_open_not_the_close():
    # plan computed on a 100 close, but the next session opens at 102: the
    # risk actually taken is 102 - 96 = 6, so the 108 target is only +1R
    g = ideas.grade(make_idea(), book_after([104, 109], first_open=102), date(2026, 7, 1), 20, 50)
    assert g["fill_price"] == 102.0 and g["status"] == "target" and g["r_multiple"] == 1.0


def test_open_beyond_stop_or_target_is_skipped():
    below = book_after([95, 97], first_open=95)
    assert ideas.grade(make_idea(), below, date(2026, 7, 1), 20, 50)["status"] == "skipped"
    above = book_after([110, 111], first_open=109)
    assert ideas.grade(make_idea(), above, date(2026, 7, 1), 20, 50)["status"] == "skipped"


def test_costs_reduce_r():
    idea = make_idea()
    idea.shares = 25
    costs = {"slippage_pct": 0.001, "commission_per_trade": 1.0}
    g = ideas.grade(idea, book_after([102, 105, 109]), date(2026, 7, 1), 20, 50, costs)
    # fill 100.1, risk 4.1; exit 108 less 0.108 slippage, 2 x $1 / 25 shares
    assert g["status"] == "target"
    assert g["r_multiple"] == round((107.892 - 100.1 - 0.08) / 4.1, 3)


def test_stop_hit_and_mae():
    # history well below the entry: the 50-day average can't invalidate first
    g = ideas.grade(make_idea(), book_after([99, 95], history_close=90), date(2026, 7, 1), 20, 50)
    assert g["status"] == "stop" and g["exit_price"] == 96.0 and g["r_multiple"] == -1.0
    assert g["mae_r"] == -1.0


def test_gap_through_stop_exits_at_open():
    # filled at 100 on the first session, then the next one gaps to 90
    book = BarBook({"T": bars_from([100] * 60, date(2026, 3, 9))[:-1]
                    + [Bar(date(2026, 6, 1), 100, 100.5, 99.5, 100, 1e7),
                       Bar(date(2026, 6, 2), 90, 91, 89, 90, 1e7)]})
    idea = make_idea(created=date(2026, 5, 29))
    g = ideas.grade(idea, book, date(2026, 7, 1), 20, 50)
    assert g["status"] == "stop" and g["exit_price"] == 90 and g["r_multiple"] == -2.5


def test_stop_and_target_same_day_counts_as_stop():
    wide = BarBook({"T": [Bar(date(2026, 6, 2), 100, 109, 95, 100, 1e7)]})
    g = ideas.grade(make_idea(), wide, date(2026, 7, 1), 20, 50)
    assert g["status"] == "stop"


def test_expiry_and_point_in_time():
    flat = book_after([101] * 30, spread=0.001)
    g = ideas.grade(make_idea(), flat, date(2026, 7, 31), 5, 50)
    assert g["status"] == "expired" and g["bars_held"] == 5
    # grading as of an earlier date never sees later bars
    early = ideas.grade(make_idea(), flat, date(2026, 6, 3), 5, 50)
    assert early["status"] == "open" and early["bars_held"] == 2


def test_short_mirror():
    g = ideas.grade(make_idea("short", 100, 104, 92), book_after([97, 93, 91]), date(2026, 7, 1), 20, 50)
    assert g["status"] == "target" and g["r_multiple"] == 2.0


# --- market -------------------------------------------------------------------


def test_regime_favorable_in_uptrend(db):
    seed_market(db, 0.002)
    c = cfg()
    book = BarBook.load(db, ["SPY", "XLK", "XLV", "XLE"])
    r = regime(book, c, END)
    assert r["regime"] == "favorable"
    assert r["policy"] == {"long": 1.0, "short": 0.0}
    assert all(s["source"] and s["as_of"] for s in r["signals"] if s["direction"] is not None)
    # macro series not ingested: listed as missing, not counted
    assert {s["id"] for s in r["signals"] if s["direction"] is None} == {"credit", "vix"}


def test_regime_defensive_in_downtrend(db):
    seed_market(db, -0.002)
    r = regime(BarBook.load(db, ["SPY", "XLK", "XLV", "XLE"]), cfg(), END)
    assert r["regime"] == "defensive" and r["policy"]["long"] == 0.0


def test_regime_unknown_without_data_sizes_like_neutral(db):
    r = regime(BarBook.load(db, ["SPY"]), cfg(), END)
    assert r["regime"] == "unknown"
    assert r["policy"] == cfg()["swing"]["regime_policy"]["neutral"]
    assert all(s["direction"] is None for s in r["signals"])


def test_sector_ranking(db):
    seed_market(db, 0.001)
    rows = sector_strength(BarBook.load(db, ["SPY", "XLK", "XLV", "XLE"]), cfg(), END)
    by_etf = {r["etf"]: r for r in rows}
    assert by_etf["XLK"]["status"] == "leading" and by_etf["XLK"]["rank"] == 1
    assert by_etf["XLV"]["status"] == "lagging"


# --- setups & pipeline --------------------------------------------------------


def seed_stock(db, ticker="AAA", trend=0.003, sector="Technology"):
    db.add(DimTicker(ticker=ticker, name=ticker, sector=sector))
    db.add(WatchlistItem(ticker=ticker))
    db.commit()
    add_prices(db, ticker, path(260, 50, trend, 0.004))


def test_uptrend_becomes_long_idea_with_sourced_signals(db):
    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg(min_net_support=1)
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    reg = regime(book, c, END, sectors)
    s = evaluate("AAA", book, ctx, c, END, reg, sectors)
    assert s["side"] == "long" and s["status"] == "idea", s.get("reason")
    cats = {sig["category"]: sig for sig in s["signals"]}
    assert set(cats) == {"technical", "sector", "insider", "congress", "fundamentals", "catalyst",
                         "contracts"}
    assert cats["technical"]["stance"] == "pro" and cats["sector"]["stance"] == "pro"
    assert "fundamentals" in s["missing"]  # never silently zero
    assert "catalyst" in s["missing"]  # no filings ingested
    assert s["plan"]["stop"] < s["plan"]["entry"] < s["plan"]["target"]


def test_short_blocked_in_favorable_regime(db):
    seed_market(db, 0.002)
    seed_stock(db, trend=-0.003, sector="Healthcare")
    c = cfg()
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    reg = regime(book, c, END, sectors)
    s = evaluate("AAA", book, ctx, c, END, reg, sectors)
    assert s["side"] == "short" and s["status"] == "regime_blocked"


def test_short_skips_earnings(db):
    seed_market(db, -0.002)
    seed_stock(db, trend=-0.003, sector="Healthcare")
    db.add(FactFundamentals(ticker="AAA", as_of=END, next_earnings_date=END + timedelta(days=3)))
    db.commit()
    c = cfg(min_net_support=1)
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    s = evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)
    assert s["status"] == "earnings_blackout"


def test_illiquid_ticker_is_refused(db):
    seed_market(db, 0.001)
    seed_stock(db)
    db.query(FactPrice).filter(FactPrice.ticker == "AAA").update({"volume": 100.0})
    db.commit()
    c = cfg()
    book, ctx = service.load(db, c, ["AAA"])
    sectors = sector_strength(book, c, END)
    s = evaluate("AAA", book, ctx, c, END, regime(book, c, END, sectors), sectors)
    assert s["status"] == "illiquid"


def test_run_daily_is_idempotent_and_one_open_idea_per_ticker(db):
    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg(min_net_support=1)
    first = service.run_daily(db, as_of=END, cfg=c, alerts=False)
    assert len(first["created"]) == 1
    again = service.run_daily(db, as_of=END, cfg=c, alerts=False)
    assert again["created"] == []
    assert db.query(SwingIdea).count() == 1
    b = service.brief(db, cfg=c)
    assert b["open_ideas"][0]["ticker"] == "AAA"
    assert "# Swing brief" in b["markdown"]
    assert any(s["status"] == "already_open" for s in b["setups"])


def test_replay_grades_ideas_and_review(db):
    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg(min_net_support=1, max_holding_days=5)
    service.replay(db, END - timedelta(days=60), END, cfg=c)
    rev = ideas.review(db)
    assert rev["overall"]["n"] >= 1
    assert set(rev["by_side"]) == {"long"}
    assert rev["by_category"]["sector"]["supported"]["n"] >= 1


def test_run_daily_safe_isolates_failures(db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bad data")

    monkeypatch.setattr(service, "run_daily", boom)
    assert service.run_daily_safe(db) is None


def test_token_insider_buy_and_small_congress_trade_do_not_vote():
    from app.models import FactCongressTrade, FactInsiderTrade
    from app.swing.setups import Context, _congress, _insider

    as_of = date(2026, 7, 1)
    ctx = Context()
    ctx.insider["T"] = [FactInsiderTrade(
        ticker="T", insider_name="Dir", code="P", value=500.0, is_10b5_1=False,
        transaction_date=date(2026, 6, 1), filing_date=date(2026, 6, 2))]
    ctx.congress["T"] = [FactCongressTrade(
        chamber="senate", member="M", ticker="T", tx_type="buy", amount_low=1001,
        amount_high=15000, transaction_date=date(2026, 5, 1), disclosure_date=date(2026, 6, 1))]
    assert _insider("T", ctx, as_of, cfg())["direction"] == 0
    assert _congress("T", ctx, as_of, cfg())["direction"] == 0
    ctx.insider["T"][0].value = 60000.0
    assert _insider("T", ctx, as_of, cfg())["direction"] == 1


def test_backtest_runs_in_memory_and_persists_summary(db):
    from app.models import BacktestRun
    from app.swing import backtest

    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg(min_net_support=1, max_holding_days=5)
    out = backtest.run(db, END - timedelta(days=60), END, ["AAA"], cfg=c)
    s = out["summary"]
    assert out["universe_source"] == "explicit" and out["sessions"] > 30
    assert s["overall"]["n"] >= 1 and s["overall"]["max_drawdown_r"] <= 0
    assert s["by_year"] and s["equity_curve"]
    assert "sector" in next(iter(s["coverage"].values()))
    assert db.query(SwingIdea).count() == 0  # live ideas untouched
    assert db.get(BacktestRun, out["id"]).summary["overall"]["n"] == s["overall"]["n"]
    assert any("Less than two years" in n for n in s["notes"])


def test_max_drawdown():
    from app.swing.backtest import max_drawdown

    assert max_drawdown([1, -1, -1, 2, -3, 1]) == -3


def test_before_ingested_history_is_missing_not_neutral():
    from app.swing.setups import Context, _insider

    ctx = Context()
    ctx.since["insider"] = date(2026, 6, 1)
    assert _insider("T", ctx, date(2025, 1, 2), cfg())["direction"] is None
    assert _insider("T", ctx, date(2026, 7, 1), cfg())["direction"] == 0


def test_portfolio_limits_refuse_stacked_risk():
    from types import SimpleNamespace

    from app.swing.service import portfolio_refusal

    c = cfg()
    c["swing"]["portfolio"] = {"max_open_risk_pct": 0.025, "max_ideas_per_sector": 1}
    setup = {"ticker": "NEW", "plan": {"risk_amount": 100.0}}
    sectors = {"NEW": "Technology", "A": "Energy", "B": "Technology"}
    two = [SimpleNamespace(ticker="A", risk_amount=100.0), SimpleNamespace(ticker="C", risk_amount=100.0)]
    assert portfolio_refusal(setup, two[:1], sectors, c) is None
    assert portfolio_refusal(setup, two, sectors, c)[0] == "portfolio_full"  # 300 > 2.5% of 10k
    tech = [SimpleNamespace(ticker="B", risk_amount=50.0)]
    assert portfolio_refusal(setup, tech, sectors, c)[0] == "sector_full"


def _rescaled(book, factor):
    from dataclasses import replace

    return BarBook({t: [replace(b, open=b.open * factor, high=b.high * factor, low=b.low * factor,
                                close=b.close * factor) for b in bars]
                    for t, bars in book._bars.items()})


def _live_idea():
    idea = make_idea()
    idea.plan = {"inputs": {"close": 100.0}}  # live ideas store the plan's close
    return idea


def test_grading_survives_a_split_rewrite_of_history():
    idea = _live_idea()
    before = ideas.grade(idea, book_after([102, 105, 109]), date(2026, 7, 1), 20, 50)
    # provider re-adjusts the whole series after a 2:1 split
    after = ideas.grade(idea, _rescaled(book_after([102, 105, 109]), 0.5), date(2026, 7, 1), 20, 50)
    assert before["status"] == after["status"] == "target"
    assert after["r_multiple"] == before["r_multiple"] == 2.0
    assert after["exit_price"] == before["exit_price"] / 2  # reported in today's scale


def test_grading_unaffected_by_dividend_readjustment():
    idea = _live_idea()
    g = ideas.grade(idea, _rescaled(book_after([101, 102, 103, 104]), 0.99), date(2026, 7, 1), 20, 50)
    ref = ideas.grade(idea, book_after([101, 102, 103, 104]), date(2026, 7, 1), 20, 50)
    assert g["status"] == ref["status"] == "open"
    assert abs(g["r_multiple"] - ref["r_multiple"]) < 1e-9


def test_adjustment_factor_uses_plan_close_and_ignores_rounding():
    idea = make_idea(entry=100.0)
    idea.plan = {"inputs": {"close": 100.00004}}
    assert ideas.adjustment_factor(idea, book_after([101])) == 1.0
    assert abs(ideas.adjustment_factor(idea, _rescaled(book_after([101]), 0.5)) - 0.5) < 1e-6
