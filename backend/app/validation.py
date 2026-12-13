"""Does a score component predict anything? Point-in-time factor validation.

On non-overlapping rebalance dates (every `horizon` trading days of the
benchmark), each factor is computed for every ticker with only the data
available that day, then compared with what the stock did over the next
`horizon` sessions relative to the benchmark (excess return).

Reported per factor — the standard quant checks:
- IC: rank (Spearman) correlation between factor and forward excess return
  on each date; mean IC, its t-stat across dates and the share of dates > 0.
  |t| < 2 means "indistinguishable from noise".
- Quintiles: average forward excess return of each fifth of the universe
  (Q5 = highest factor) and the Q5-Q1 spread with its t-stat.
- Bands (0-100 scores only): average forward excess for >=60 / 40-60 / <=40,
  i.e. whether the dashboard's "leaning bullish/bearish" labels mean anything.

Only factors that can be rebuilt point-in-time over the whole window are
testable: price-based momentum, and fundamentals rebuilt from SEC XBRL
filings (fundamentals_pit: only filings published before each date).
Insider and congress history starts with the first ingest, so they are
listed as untestable rather than silently skipped.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import mean, pstdev
from typing import Any, Callable

from sqlalchemy.orm import Session

from .config import get_scoring_config
from .fundamentals_pit import PitCompany
from .fundamentals_pit import score as pit_score
from .scoring import momentum
from .swing.bars import BarBook

LONG_LOOKBACK = 252  # ~12 months of trading days
SKIP_RECENT = 21     # ~1 month: the short-term reversal window


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2.0
        i = j + 1
    return ranks


def spearman(x: list[float], y: list[float]) -> float | None:
    if len(x) < 5:
        return None
    rx, ry = _ranks(x), _ranks(y)
    mx, my = mean(rx), mean(ry)
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


def t_stat(xs: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    sd = pstdev(xs) * math.sqrt(len(xs) / (len(xs) - 1))
    return round(mean(xs) / (sd / math.sqrt(len(xs))), 2) if sd > 0 else None


def _mom_12_1(bars) -> float | None:
    if len(bars) < LONG_LOOKBACK + 1:
        return None
    start, end = bars[-LONG_LOOKBACK - 1].close, bars[-SKIP_RECENT - 1].close
    return end / start - 1.0 if start > 0 else None


def _ma_trend(bars) -> float | None:
    """Price vs its 200-day average (the long-trend ingredient on its own)."""
    if len(bars) < 200:
        return None
    ma = sum(b.close for b in bars[-200:]) / 200
    return bars[-1].close / ma - 1.0 if ma > 0 else None


def summarize(rows: list[tuple[date, float, float]], bands: bool) -> dict[str, Any]:
    """rows = (date, factor value, forward excess return)."""
    by_date: dict[date, list[tuple[float, float]]] = {}
    for d, f, r in rows:
        by_date.setdefault(d, []).append((f, r))
    ics, spreads = [], []
    quint: list[list[float]] = [[] for _ in range(5)]
    for pairs in by_date.values():
        if len(pairs) < 10:
            continue
        ic = spearman([p[0] for p in pairs], [p[1] for p in pairs])
        if ic is not None:
            ics.append(ic)
        ordered = sorted(pairs, key=lambda p: p[0])
        n = len(ordered)
        q_means = []
        for q in range(5):
            chunk = ordered[q * n // 5:(q + 1) * n // 5]
            m = mean(p[1] for p in chunk)
            quint[q].append(m)
            q_means.append(m)
        spreads.append(q_means[4] - q_means[0])
    out: dict[str, Any] = {
        "dates": len(ics),
        "observations": len(rows),
        "mean_ic": round(mean(ics), 4) if ics else None,
        "ic_t": t_stat(ics),
        "ic_positive_share": round(sum(1 for i in ics if i > 0) / len(ics), 3) if ics else None,
        "quintile_excess": [round(mean(q), 4) if q else None for q in quint],
        "q5_minus_q1": round(mean(spreads), 4) if spreads else None,
        "spread_t": t_stat(spreads),
        "spread_positive_share": round(sum(1 for s in spreads if s > 0) / len(spreads), 3) if spreads else None,
    }
    if bands:
        groups = {"bullish_>=60": [r for _, f, r in rows if f >= 60],
                  "neutral_40_60": [r for _, f, r in rows if 40 < f < 60],
                  "bearish_<=40": [r for _, f, r in rows if f <= 40]}
        out["bands"] = {k: {"n": len(v), "mean_excess": round(mean(v), 4) if v else None,
                            "beat_benchmark_share": round(sum(1 for x in v if x > 0) / len(v), 3) if v else None}
                        for k, v in groups.items()}
    return out


def validate(db: Session, tickers: list[str], start: date, end: date, horizon: int = 21,
             cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or get_scoring_config()
    bench_ticker = cfg["benchmark_ticker"]
    names = [t for t in dict.fromkeys(tickers) if t != bench_ticker]
    book = BarBook.load(db, [*names, bench_ticker])
    bench = [b for b in book.upto(bench_ticker, end)]
    idx = [i for i, b in enumerate(bench) if start <= b.date and i + horizon < len(bench)]
    rebal = idx[::horizon]

    companies = {t: PitCompany.load(db, t, closes=[(b.date, b.close) for b in book.upto(t, end)])
                 for t in names}
    have_xbrl = sum(1 for c in companies.values() if c.has_facts)
    trend_days = int(((cfg["fundamentals"].get("trend") or {}).get("min_days_apart")) or 60)
    cache: dict[tuple[str, date], dict[str, Any]] = {}

    def pit(t: str, d: date) -> dict[str, Any]:
        key = (t, d)
        if key not in cache:
            c = companies[t]
            cache[key] = c.metrics(d) if c.has_facts else {}
        return cache[key]

    def fund_score(t: str, d: date) -> float | None:
        if not companies[t].has_facts:
            return None
        prev = companies[t].metrics(d - timedelta(days=trend_days))
        got = pit_score(pit(t, d), cfg, prev)
        return got["score"] if got else None

    def metric(name: str):
        return lambda t, bars, d: pit(t, d).get(name)

    factors: dict[str, Callable[[str, Any, date], float | None]] = {
        "momentum_score": lambda t, bars, d: (momentum.compute(db, t, cfg, d) or {}).get("score"),
        "mom_12_1": lambda t, bars, d: _mom_12_1(bars),
        "price_vs_200d": lambda t, bars, d: _ma_trend(bars),
        "fundamentals_score": lambda t, bars, d: fund_score(t, d),
        "revenue_growth_yoy": metric("revenue_growth_yoy"),
        "operating_margin": metric("operating_margin"),
        "earnings_yield": metric("earnings_yield"),
        "fcf_yield": metric("fcf_yield"),
        "gross_profitability": metric("gross_profitability"),
        "book_to_market": metric("book_to_market"),
        "low_debt_to_equity": lambda t, bars, d: (
            -pit(t, d)["debt_to_equity"] if pit(t, d).get("debt_to_equity") is not None
            and not pit(t, d).get("negative_equity") else None),
    }
    rows: dict[str, list[tuple[date, float, float]]] = {k: [] for k in factors}
    for i in rebal:
        d = bench[i].date
        b_fwd = bench[i + horizon].close / bench[i].close - 1.0
        for t in names:
            bars = book.upto(t, d)
            if not bars or bars[-1].date != d:
                continue  # no bar that day (halted, not yet listed, stale)
            later = book.after(t, d, bench[i + horizon].date)
            if len(later) < horizon * 0.8 or bars[-1].close <= 0:
                continue
            fwd = later[-1].close / bars[-1].close - 1.0
            excess = fwd - b_fwd
            for name, fn in factors.items():
                v = fn(t, bars, d)
                if v is not None:
                    rows[name].append((d, float(v), excess))
    return {
        "start": start, "end": end, "horizon_sessions": horizon, "rebalance_dates": len(rebal),
        "universe_size": len(names), "benchmark": bench_ticker,
        "xbrl_coverage": {"tickers_with_filings": have_xbrl, "universe": len(names)},
        "factors": {name: summarize(r, bands=name.endswith("_score")) for name, r in rows.items()},
        "untestable": {
            "insider": "Form 4 history only from the first ingest — not 5 years point-in-time.",
            "congress": "Senate disclosures only from the first ingest; House source defunct.",
        },
        "caveats": [
            "Universe = today's list: survivorship bias (companies that failed or shrank are absent).",
            "Excess return vs the benchmark, before costs; factors are ranked, not traded.",
            "Non-overlapping rebalance dates: each date is an independent cross-section.",
            "Fundamentals: as-reported XBRL filed strictly before each date; ratios are not "
            "sector-neutral (banks/REITs compared with industrials) — same as the live score.",
        ],
    }
