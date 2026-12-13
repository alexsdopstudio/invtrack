"""Demo seed: populates the database with realistic sample data (routed
through the real parsers/upserts where possible) so the app can be exercised
end-to-end without network access. Dates are generated relative to today so
scoring windows always have data. Clearly synthetic — for demo/dev only."""

import copy
import random
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .alerts import detect_alerts
from .ingestion.congress import parse_stock_watcher_rows, upsert_trades
from .ingestion.fundamentals import upsert_snapshot
from .ingestion.insider import upsert_insider_trades
from .ingestion.prices import upsert_prices
from .ingestion.tickers import upsert_tickers
from .models import WatchlistItem
from .scoring import engine

DEMO_TICKERS = {
    "AAPL": ("Apple Inc.", "0000320193", "Technology"),
    "MSFT": ("Microsoft Corporation", "0000789019", "Technology"),
    "NVDA": ("NVIDIA Corporation", "0001045810", "Technology"),
    "UNH": ("UnitedHealth Group Incorporated", "0000731766", "Healthcare"),
}

# Not on the watchlist: they surface in the Radar (discovery) section.
DISCOVERY_TICKERS = {
    "PLTR": ("Palantir Technologies Inc.", "0001321655", "Technology"),
    "AVGO": ("Broadcom Inc.", "0001730168", "Technology"),
    # Insider Radar material: found by the market-wide Form 4 scan, no
    # congressional activity at all.
    "CRWD": ("CrowdStrike Holdings, Inc.", "0001535527", "Technology"),
}

# Benchmark for excess-return comparisons; gets a dim row (so /stats works)
# and prices, but no watchlist/discovery/scoring role.
BENCHMARK = {"SPY": ("SPDR S&P 500 ETF Trust", "0000884394", None)}


# Sector ETFs (start price, daily drift): technology leads, healthcare lags —
# consistent with the demo stocks (NVDA/PLTR strong, UNH weak).
SECTOR_ETF_PATHS = {
    "XLK": (210.0, 0.0011), "XLV": (145.0, -0.0007), "XLF": (42.0, 0.0005),
    "XLE": (92.0, 0.0000), "XLY": (185.0, 0.0004), "XLP": (78.0, 0.0002),
    "XLI": (125.0, 0.0006), "XLU": (70.0, 0.0001), "XLB": (88.0, 0.0003),
    "XLRE": (40.0, -0.0002), "XLC": (82.0, 0.0007),
}


def _d(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).strftime("%m/%d/%Y")


def _senate_row(senator, ticker, tx_type, amount, tx_days_ago, disclosure_days_ago):
    return {
        "senator": senator,
        "ticker": ticker,
        "type": tx_type,
        "amount": amount,
        "transaction_date": _d(tx_days_ago),
        "disclosure_date": _d(disclosure_days_ago),
        "asset_description": f"{ticker} common stock",
        "demo": True,
    }


def _house_row(rep, ticker, tx_type, amount, tx_days_ago, disclosure_days_ago):
    return {
        "representative": rep,
        "ticker": ticker,
        "type": tx_type,
        "amount": amount,
        "transaction_date": (date.today() - timedelta(days=tx_days_ago)).strftime("%Y-%m-%d"),
        "disclosure_date": _d(disclosure_days_ago),
        "asset_description": f"{ticker} common stock",
        "demo": True,
    }


def seed_demo(db: Session) -> dict[str, int]:
    counts: dict[str, int] = {}

    all_dims = {**DEMO_TICKERS, **DISCOVERY_TICKERS, **BENCHMARK}
    counts["tickers"] = upsert_tickers(
        db,
        [
            {"ticker": t, "name": name, "cik": cik}
            for t, (name, cik, _sector) in all_dims.items()
        ],
    )
    for ticker, (_name, _cik, sector) in all_dims.items():
        from .models import DimTicker

        dim = db.get(DimTicker, ticker)
        if dim is not None:
            dim.sector = sector
    for ticker in DEMO_TICKERS:
        if not db.query(WatchlistItem).filter_by(ticker=ticker).first():
            db.add(WatchlistItem(ticker=ticker, notes="demo seed"))
    db.commit()
    counts["watchlist"] = len(DEMO_TICKERS)

    senate = [
        _senate_row("Sen. Alpha Example", "NVDA", "Purchase", "$50,001 - $100,000", 40, 12),
        _senate_row("Sen. Beta Example", "NVDA", "Purchase", "$15,001 - $50,000", 35, 9),
        _senate_row("Sen. Gamma Example", "NVDA", "Purchase", "$100,001 - $250,000", 30, 6),
        _senate_row("Sen. Alpha Example", "AAPL", "Purchase", "$15,001 - $50,000", 55, 20),
        _senate_row("Sen. Delta Example", "UNH", "Sale (Full)", "$250,001 - $500,000", 45, 14),
        # Radar (discovery) material: not on the demo watchlist
        _senate_row("Sen. Alpha Example", "PLTR", "Purchase", "$100,001 - $250,000", 22, 8),
        _senate_row("Sen. Beta Example", "PLTR", "Purchase", "$50,001 - $100,000", 18, 6),
        _senate_row("Sen. Gamma Example", "PLTR", "Purchase", "$15,001 - $50,000", 14, 3),
        _senate_row("Sen. Delta Example", "AVGO", "Purchase", "$50,001 - $100,000", 26, 11),
        # Old, fully-elapsed trades: outside every scoring window, they exist
        # to power the track-record page and politician leaderboard (forward
        # returns need 90+ elapsed days). Alpha repeatedly bought the strong
        # risers, Delta a steady faller — four windows each so the averaged
        # excess return dominates the day-to-day noise and the two get
        # visibly different skill weights.
        _senate_row("Sen. Alpha Example", "PLTR", "Purchase", "$50,001 - $100,000", 250, 220),
        _senate_row("Sen. Alpha Example", "NVDA", "Purchase", "$50,001 - $100,000", 230, 200),
        _senate_row("Sen. Alpha Example", "PLTR", "Purchase", "$15,001 - $50,000", 205, 180),
        _senate_row("Sen. Alpha Example", "NVDA", "Purchase", "$15,001 - $50,000", 175, 150),
        _senate_row("Sen. Delta Example", "UNH", "Purchase", "$100,001 - $250,000", 280, 250),
        _senate_row("Sen. Delta Example", "UNH", "Purchase", "$50,001 - $100,000", 260, 230),
        _senate_row("Sen. Delta Example", "UNH", "Purchase", "$50,001 - $100,000", 250, 220),
        _senate_row("Sen. Delta Example", "UNH", "Purchase", "$15,001 - $50,000", 220, 190),
    ]
    house = [
        _house_row("Rep. Epsilon Example", "NVDA", "purchase", "$1,001 - $15,000", 25, 5),
        _house_row("Rep. Zeta Example", "MSFT", "purchase", "$15,001 - $50,000", 50, 18),
        _house_row("Rep. Eta Example", "UNH", "sale_partial", "$50,001 - $100,000", 38, 10),
        _house_row("Rep. Theta Example", "UNH", "sale_full", "$15,001 - $50,000", 28, 7),
        _house_row("Rep. Iota Example", "UNH", "sale_partial", "$100,001 - $250,000", 20, 4),
    ]
    counts["congress"] = upsert_trades(
        db,
        parse_stock_watcher_rows(senate, "senate") + parse_stock_watcher_rows(house, "house"),
    )

    def insider(acc, ticker, cik, name, title, officer, days_ago, code, shares, price, plan=None):
        return {
            "accession_no": acc,
            "row_index": 0,
            "cik": cik,
            "ticker": ticker,
            "insider_name": name,
            "insider_title": title,
            "is_officer": officer,
            "is_director": not officer,
            "transaction_date": date.today() - timedelta(days=days_ago),
            "code": code,
            "is_10b5_1": plan,
            "shares": shares,
            "price": price,
            "value": shares * price,
            "raw": {"demo": True},
        }

    counts["insider"] = upsert_insider_trades(
        db,
        [
            insider("0000000000-25-000001", "NVDA", "0001045810", "Chen Example", "EVP", True, 15, "P", 5000, 130.0),
            insider("0000000000-25-000002", "NVDA", "0001045810", "Rivera Example", None, False, 12, "P", 2000, 132.5),
            insider("0000000000-25-000003", "AAPL", "0000320193", "Kim Example", "CFO", True, 30, "S", 10000, 210.0),
            insider("0000000000-25-000004", "MSFT", "0000789019", "Osei Example", "VP Eng", True, 22, "P", 1500, 420.0),
            # Pre-scheduled 10b5-1 plan sale: excluded from the insider score
            # (plan_sale_discount), still visible in the trades table.
            insider("0000000000-25-000005", "UNH", "0000731766", "Novak Example", "CEO", True, 18, "S", 8000, 480.0, plan=True),
            insider("0000000000-25-000006", "UNH", "0000731766", "Patel Example", None, False, 10, "S", 3000, 465.0),
            # more discretionary sellers: the risk flag needs >= 2 outside 10b5-1
            # plans, and 3+ makes it "serious" (which also raises an alert)
            insider("0000000000-25-000010", "UNH", "0000731766", "Lopez Example", None, False, 8, "S", 2000, 470.0),
            insider("0000000000-25-000011", "UNH", "0000731766", "Gray Example", None, False, 6, "S", 1000, 468.0),
            # CRWD cluster: three distinct open-market buyers inside 30 days —
            # what the market-wide Form 4 scan surfaces on the Insider Radar.
            insider("0000000000-25-000007", "CRWD", "0001535527", "Ito Example", "CEO", True, 16, "P", 2000, 310.0),
            insider("0000000000-25-000008", "CRWD", "0001535527", "Mora Example", "CFO", True, 12, "P", 1200, 318.0),
            insider("0000000000-25-000009", "CRWD", "0001535527", "Sy Example", None, False, 7, "P", 900, 325.0),
        ],
    )

    fundamentals = {
        "AAPL": {"revenue_growth_yoy": 0.06, "gross_margin": 0.46, "operating_margin": 0.31,
                 "debt_to_equity": 1.45, "pe": 32.0, "forward_pe": 28.0, "market_cap": 3.2e12,
                 "current_ratio": 0.95, "total_cash": 6.5e10,
                 "quarterly_operating_cashflow": 2.9e10, "insider_ownership_pct": 0.001},
        "MSFT": {"revenue_growth_yoy": 0.15, "gross_margin": 0.69, "operating_margin": 0.44,
                 "debt_to_equity": 0.35, "pe": 34.0, "forward_pe": 30.0, "market_cap": 3.1e12,
                 "current_ratio": 1.3, "total_cash": 8.0e10,
                 "quarterly_operating_cashflow": 3.4e10, "insider_ownership_pct": 0.0005},
        "NVDA": {"revenue_growth_yoy": 0.62, "gross_margin": 0.75, "operating_margin": 0.58,
                 "debt_to_equity": 0.22, "pe": 45.0, "forward_pe": 33.0, "market_cap": 3.0e12,
                 "current_ratio": 4.1, "total_cash": 3.8e10,
                 "quarterly_operating_cashflow": 1.5e10, "insider_ownership_pct": 0.04},
        "UNH": {"revenue_growth_yoy": 0.07, "gross_margin": 0.24, "operating_margin": 0.08,
                 "debt_to_equity": 0.85, "pe": 12.0, "forward_pe": 11.0, "market_cap": 4.5e11,
                 "current_ratio": 0.9, "total_cash": 2.5e10,
                 "quarterly_operating_cashflow": 8.0e9,  # insider ownership: unknown
                 # crowded short: shorts on UNH are skipped as squeeze candidates
                 "shares_short": 2.0e8, "short_pct_float": 0.22, "days_to_cover": 8.5},
        # discovery ticker sized to pass most screener criteria (demo of the
        # aggressive-growth profile: small, fast-growing, high-margin, solvent)
        "PLTR": {"revenue_growth_yoy": 0.30, "gross_margin": 0.80, "operating_margin": 0.16,
                 "debt_to_equity": 0.10, "pe": 60.0, "forward_pe": 48.0, "market_cap": 1.5e9,
                 "current_ratio": 5.9, "total_cash": 3.0e9,
                 "quarterly_operating_cashflow": -5.0e7, "insider_ownership_pct": 0.13,
                 "shares_short": 2.6e8, "short_pct_float": 0.12, "days_to_cover": 2.1},
        # AVGO stays congress-only on purpose (missing-data paths in Radar + screener)
    }
    # Next earnings dates: NVDA reports inside the 14-day window (drives the
    # "earnings soon" risk flag), MSFT comfortably later, the rest unknown.
    earnings = {"NVDA": 10, "MSFT": 40}
    for t, days_ahead in earnings.items():
        fundamentals[t]["next_earnings_date"] = date.today() + timedelta(days=days_ahead)
    for snap in fundamentals.values():
        if "short_pct_float" in snap:
            snap["short_interest_date"] = date.today() - timedelta(days=12)

    counts["fundamentals"] = sum(
        upsert_snapshot(db, t, {**snap, "raw": {"demo": True}}, date.today())
        for t, snap in fundamentals.items()
    )

    # Older snapshots (~1 quarter back) so the fundamentals trend adjustment
    # is visible: NVDA's growth just accelerated, UNH's margin deteriorated.
    trend_overrides = {
        "NVDA": {"revenue_growth_yoy": 0.55},
        "UNH": {"operating_margin": 0.11},
    }
    for t, overrides in trend_overrides.items():
        old_snap = {**fundamentals[t], **overrides, "raw": {"demo": True, "older": True}}
        old_snap.pop("next_earnings_date", None)
        counts["fundamentals"] += upsert_snapshot(
            db, t, old_snap, date.today() - timedelta(days=90)
        )

    rng = random.Random(42)
    # SPY is the benchmark for excess-return comparisons (track record page).
    start_prices = {"AAPL": 195.0, "MSFT": 410.0, "NVDA": 105.0, "UNH": 520.0, "PLTR": 24.0, "CRWD": 290.0, "SPY": 520.0}
    drift = {"AAPL": 0.0004, "MSFT": 0.0006, "NVDA": 0.0018, "UNH": -0.0012, "PLTR": 0.0022, "CRWD": 0.0014, "SPY": 0.0005}
    # The benchmark moves like an index (diversified -> low daily noise);
    # single stocks keep their much larger idiosyncratic wiggle.
    noise = {"SPY": 0.004}
    counts["prices"] = 0
    for ticker, price in start_prices.items():
        rows = []
        p = price
        for days_ago in range(365, 0, -1):
            d = date.today() - timedelta(days=days_ago)
            if d.weekday() >= 5:
                continue
            p *= 1 + drift[ticker] + rng.gauss(0, noise.get(ticker, 0.015))
            rows.append(
                {
                    "date": d,
                    "open": round(p * (1 + rng.gauss(0, 0.003)), 2),
                    "high": round(p * 1.01, 2),
                    "low": round(p * 0.99, 2),
                    "close": round(p, 2),
                    "volume": float(rng.randint(20_000_000, 90_000_000)),
                }
            )
        counts["prices"] += upsert_prices(db, ticker, rows)

    # Sector ETFs for the swing layer (sector relative strength + breadth).
    # Separate RNG so the stock/benchmark series above stay byte-identical.
    rng_etf = random.Random(1234)
    for etf, (start, etf_drift) in SECTOR_ETF_PATHS.items():
        rows = []
        p = start
        for days_ago in range(365, 0, -1):
            d = date.today() - timedelta(days=days_ago)
            if d.weekday() >= 5:
                continue
            p *= 1 + etf_drift + rng_etf.gauss(0, 0.007)
            rows.append({"date": d, "open": round(p * (1 + rng_etf.gauss(0, 0.002)), 2),
                         "high": round(p * 1.008, 2), "low": round(p * 0.992, 2),
                         "close": round(p, 2), "volume": float(rng_etf.randint(5_000_000, 20_000_000))})
        counts["prices"] += upsert_prices(db, etf, rows)

    # SEC filings index (8-K item codes): the catalyst calendar. Every ticker
    # gets a 10-Q; NVDA/CRWD/AAPL had earnings releases (their price reaction
    # votes in swing setups), UNH a red-flag impairment + officer change.
    from .ingestion.filings import upsert_filings

    def filing(acc, ticker, cik, form, days_ago, items=None):
        d = date.today() - timedelta(days=days_ago)
        return {"accession_no": acc, "ticker": ticker, "cik": cik, "form": form,
                "filing_date": d, "report_date": d, "items": items,
                "primary_doc": f"{ticker.lower()}-demo.htm", "url": None, "raw": {"demo": True}}

    filings = []
    for n, (t, (_name, cik, _sector)) in enumerate({**DEMO_TICKERS, **DISCOVERY_TICKERS}.items()):
        filings.append(filing(f"0000000000-26-1{n:05d}", t, cik, "10-Q", 60 + n))
    filings += [
        filing("0000000000-26-200001", "NVDA", "0001045810", "8-K", 20, "2.02,9.01"),
        filing("0000000000-26-200002", "CRWD", "0001535527", "8-K", 12, "2.02,9.01"),
        filing("0000000000-26-200003", "AAPL", "0000320193", "8-K", 35, "2.02,9.01"),
        filing("0000000000-26-200004", "UNH", "0000731766", "8-K", 9, "2.06,5.02"),
        filing("0000000000-26-200005", "PLTR", "0001321655", "8-K", 4, "1.01,7.01"),
        filing("0000000000-26-200006", "MSFT", "0000789019", "8-K", 3, "2.02,9.01"),
    ]
    counts["filings"] = upsert_filings(db, filings)

    # FRED macro series for the regime: high-yield spread drifting in a
    # calm range, VIX mean-reverting around 16 with one stress spike.
    from .ingestion.macro import upsert_series

    rng_macro = random.Random(99)
    oas, vix, oas_rows, vix_rows = 3.4, 16.0, [], []
    for days_ago in range(365, 0, -1):
        d = date.today() - timedelta(days=days_ago)
        if d.weekday() >= 5:
            continue
        spike = 9.0 if 200 <= days_ago <= 205 else 0.0
        oas = max(2.5, oas + rng_macro.gauss(0, 0.04) + (0.08 if 190 <= days_ago <= 215 else -0.005))
        vix = max(10.0, vix + 0.15 * (16.0 - vix) + rng_macro.gauss(0, 1.0)) + spike * 0.3
        oas_rows.append({"series_id": "BAMLH0A0HYM2", "date": d, "value": round(oas, 2)})
        vix_rows.append({"series_id": "VIXCLS", "date": d, "value": round(vix, 2)})
    counts["macro"] = upsert_series(db, "BAMLH0A0HYM2", oas_rows) + upsert_series(db, "VIXCLS", vix_rows)

    # Federal contracts (USAspending shape): PLTR is a government contractor —
    # a recent Army award is material for the demo's small market cap.
    from .ingestion.contracts import upsert_contracts

    def award(aid, ticker, recipient, amount, days_ago, agency, desc):
        start = date.today() - timedelta(days=days_ago)
        return {"award_id": aid, "ticker": ticker, "recipient_name": recipient, "amount": amount,
                "start_date": start, "end_date": start + timedelta(days=365), "agency": agency,
                "sub_agency": None, "description": desc, "raw": {"demo": True}}

    counts["contracts"] = upsert_contracts(db, [
        award("CONT_AWD_DEMO1", "PLTR", "PALANTIR USG INC", 4.1e7, 25, "Department of Defense",
              "DATA ANALYTICS PLATFORM (demo)"),
        award("CONT_AWD_DEMO2", "PLTR", "PALANTIR USG INC", 1.2e7, 140, "Department of Homeland Security",
              "SOFTWARE LICENSES (demo)"),
        award("CONT_AWD_DEMO3", "MSFT", "MICROSOFT CORPORATION", 2.5e7, 40, "General Services Administration",
              "CLOUD SERVICES (demo)"),
    ])

    # 13F holdings for two demo funds over the last two quarter ends, so the
    # Funds page shows new / added / reduced / exited positions offline.
    from .ingestion.funds import name_index, upsert_holdings

    today = date.today()
    q_end = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1) - timedelta(days=1)
    if (today - q_end).days < 46:  # latest quarter not public yet -> step back
        q_end = date(q_end.year, 3 * ((q_end.month - 1) // 3) + 1, 1) - timedelta(days=1)
    q_prev = date(q_end.year, 3 * ((q_end.month - 1) // 3) + 1, 1) - timedelta(days=1)
    idx = name_index(db)

    def pos(cusip, issuer, shares, price):
        return {"cusip": cusip, "issuer": issuer, "title_class": "COM", "value": shares * price,
                "shares": shares, "put_call": ""}

    funds_rows = 0
    for cik, fname, books in [
        ("0009990001", "Demo Value Partners (demo)", [
            [pos("037833100", "APPLE INC", 9.0e6, 220), pos("594918104", "MICROSOFT CORP", 2.0e6, 430),
             pos("91324P102", "UNITEDHEALTH GROUP INC", 1.5e6, 520)],
            [pos("037833100", "APPLE INC", 7.0e6, 230), pos("594918104", "MICROSOFT CORP", 2.05e6, 450),
             pos("67066G104", "NVIDIA CORPORATION", 1.2e6, 140)],
        ]),
        ("0009990002", "Demo Growth Capital (demo)", [
            [pos("69608A108", "PALANTIR TECHNOLOGIES INC", 4.0e6, 70), pos("67066G104", "NVIDIA CORPORATION", 3.0e6, 125)],
            [pos("69608A108", "PALANTIR TECHNOLOGIES INC", 6.5e6, 85), pos("67066G104", "NVIDIA CORPORATION", 3.1e6, 140),
             pos("22788C105", "CROWDSTRIKE HOLDINGS INC", 4.0e5, 360)],
        ]),
    ]:
        for i, (period, book) in enumerate(zip([q_prev, q_end], books)):
            filing = {"accession_no": f"DEMO13F-{cik[-1]}-{i}", "period": period,
                      "filing_date": period + timedelta(days=44)}
            funds_rows += upsert_holdings(db, cik, fname, filing, book, idx)
    counts["fund_holdings"] = funds_rows

    # Second price source (Tiingo shape) for the cross-check: matches our
    # closes except one AAPL day that disagrees by ~5%, so the Data health
    # page shows a source_disagreement warning offline.
    from .ingestion.tiingo import upsert_alt
    from .models import FactPrice

    alt_rows = 0
    for t in ("AAPL", "MSFT", "NVDA"):
        bars = db.scalars(select(FactPrice).where(FactPrice.ticker == t)
                          .order_by(FactPrice.date.desc()).limit(60)).all()
        rows = []
        for i, b in enumerate(bars):
            adj = b.close * (1.05 if (t == "AAPL" and i == 10) else 1.0)
            rows.append({"date": b.date, "close": adj, "adj_close": adj, "volume": b.volume,
                         "raw": {"demo": True}})
        alt_rows += upsert_alt(db, t, rows)
    counts["alt_prices"] = alt_rows

    counts["scores"] = len(engine.compute_and_store(db))

    # Backdated score history (past ~5 months) so the "why did my score
    # change" timeline renders offline AND the track-record page has scores
    # old enough for 30/90-day forward returns. Synthesized from the real
    # latest breakdown with drifting contributions.
    from .models import Score

    rng2 = random.Random(7)
    latest_scores = engine.compute_and_store(db)
    counts["score_history"] = 0
    for s in latest_scores:
        drift_total = 0.0
        for days_ago in range(150, 0, -5):
            components = copy.deepcopy(s.components)
            wobble = rng2.uniform(-6, 6) + drift_total
            drift_total -= rng2.uniform(-1.0, 1.0)  # gentle zero-mean walk
            total = max(0.0, min(100.0, s.total + wobble))
            scale = total / s.total if s.total else 1.0
            for comp in components.values():
                if comp.get("status") == "ok":
                    comp["contribution"] = round(comp["contribution"] * scale, 2)
                    comp["score"] = round(min(100.0, comp["score"] * scale), 2)
            db.add(
                Score(
                    ticker=s.ticker,
                    total=round(total, 2),
                    components=components,
                    computed_at=datetime.combine(
                        date.today() - timedelta(days=days_ago),
                        time(hour=8),
                        tzinfo=timezone.utc,
                    ),
                )
            )
            counts["score_history"] += 1
    db.commit()

    counts["alerts"] = len(detect_alerts(db))

    # Swing layer: replay the daily pipeline point-in-time over the last
    # ~7 months so ideas, graded outcomes and the review have history; then
    # today's run (which may raise swing alerts).
    from .swing import service as swing

    swing.replay(db, date.today() - timedelta(days=210), date.today() - timedelta(days=1))
    swing.run_daily(db)
    from .models import SwingIdea

    counts["swing_ideas"] = db.query(SwingIdea).count()

    # A stored backtest over the demo's year of bars (in memory, separate
    # from the live ideas above) so the Backtest panel renders offline.
    from .swing import backtest

    bt = backtest.run(db, date.today() - timedelta(days=330), date.today())
    counts["backtest_trades"] = bt["summary"]["overall"]["n"]
    counts["ingestion_runs"] = seed_ingestion_log(db)
    return counts


def _host(ok: int, failed: int = 0, fail_status: str = "403",
          errors: list[str] | None = None, ok_status: str = "200") -> dict:
    statuses = {ok_status: ok} if ok else {}
    if failed:
        statuses[fail_status] = failed
    return {"ok": ok, "failed": failed, "statuses": statuses, "errors": errors or []}


def seed_ingestion_log(db: Session, days: int = 14) -> int:
    """Synthetic 14-day ingestion history (one daily refresh per day) so the
    Ingestion log page renders offline. Mirrors real-world behaviour: the
    House source is dead (403 every day), the Senate site blocked two
    refreshes, Yahoo throttled a few tickers some days (partial), the rest
    worked. Idempotent: skipped once call-tracked runs exist."""
    from datetime import datetime, timezone

    from .models import IngestionRun

    if db.query(IngestionRun).filter(IngestionRun.calls_ok.is_not(None)).count():
        return 0  # already seeded (or real call-tracked runs exist): leave them
    n = 0
    today = datetime.now(timezone.utc).replace(hour=7, minute=0, second=0, microsecond=0)
    for ago in range(days - 1, -1, -1):
        day = today - timedelta(days=ago)
        if day.weekday() in (6, 0):  # scheduler runs Tue-Sat
            continue
        senate_blocked = ago in (3, 9)
        yahoo_misses = 2 if ago in (1, 5, 8) else 0
        plan = [
            ("tickers", "ok", 10_300, {"www.sec.gov": _host(1)}, None),
            ("congress", "ok" if not senate_blocked else "error", 0 if senate_blocked else 6 + ago % 5, {
                "efdsearch.senate.gov": _host(0, 1, errors=["/search/home/: HTTP 403"])
                if senate_blocked else _host(9 + ago % 7),
                "house-stock-watcher-data.s3-us-west-2.amazonaws.com": _host(
                    0, 1, errors=["/data/all_transactions.json: HTTP 403"]),
            }, "[demo] all congressional sources failed (senate: 403 Forbidden; house: 403 Forbidden)"
                if senate_blocked else None),
            ("insider", "ok", 3 + ago % 4, {
                "data.sec.gov": _host(6), "www.sec.gov": _host(4 + ago % 6)}, None),
            ("fundamentals", "ok", 9, {"yfinance": _host(9, ok_status="ok")}, None),
            ("prices", "ok", 25 - yahoo_misses, {"yfinance": _host(
                25 - yahoo_misses, yahoo_misses, "no data",
                [f"{t}: no bars returned" for t in ("AVGO", "PLTR")][:yahoo_misses], "ok")}, None),
            ("filings", "ok", ago % 3, {"data.sec.gov": _host(6)}, None),
            ("macro", "ok", 3, {"fred.stlouisfed.org": _host(3)}, None),
            ("contracts", "ok", ago % 2, {"api.usaspending.gov": _host(6)}, None),
        ]
        for i, (source, status, rows, detail, error) in enumerate(plan):
            started = day + timedelta(minutes=2 * i)
            ok = sum(h["ok"] for h in detail.values())
            failed = sum(h["failed"] for h in detail.values())
            db.add(IngestionRun(
                source=source, status=status, rows_upserted=rows, error=error,
                started_at=started, finished_at=started + timedelta(seconds=40),
                calls_ok=ok, calls_failed=failed, call_detail=detail,
            ))
            n += 1
    db.commit()
    return n
