"""Top of the funnel: market regime and sector relative strength.

Regime = a handful of transparent signals on the benchmark (trend vs its
moving averages, market breadth across sector ETFs, volatility stress), each
voting +1/0/-1. The vote total classifies the market as favorable, neutral or
defensive, and the regime policy in scoring.yaml turns that into a risk
multiplier per side (longs and shorts are filtered differently)."""

import math
from datetime import date
from statistics import median
from typing import Any

from .bars import BarBook, realized_vol, sma, window_return

PRICE_SOURCE = "yfinance daily prices"


def _signal(sig_id: str, label: str, direction: int | None, value: Any, detail: str,
            source: str, as_of: date | None) -> dict[str, Any]:
    return {
        "id": sig_id,
        "label": label,
        "direction": direction,  # +1 supportive, -1 hostile, 0 neutral, None missing
        "value": value,
        "detail": detail,
        "source": source,
        "as_of": as_of.isoformat() if as_of else None,
    }


def sector_etfs(cfg: dict[str, Any]) -> dict[str, str]:
    return dict(cfg["swing"].get("sector_etfs") or {})


def sector_strength(book: BarBook, cfg: dict[str, Any], as_of: date) -> list[dict[str, Any]]:
    """Sector ETFs ranked by relative strength vs the benchmark: average of
    the ~1-month and ~3-month excess return. Top third = leading, bottom
    third = lagging. ETFs without enough history are listed as missing."""
    sw = cfg["swing"]
    benchmark = cfg["benchmark_ticker"]
    fast, slow = sw["rs_fast_bars"], sw["rs_window_bars"]
    bench = book.upto(benchmark, as_of)
    b_fast, b_slow = window_return(bench, fast), window_return(bench, slow)

    rows: list[dict[str, Any]] = []
    for sector, etf in sector_etfs(cfg).items():
        bars = book.upto(etf, as_of)
        r_fast, r_slow = window_return(bars, fast), window_return(bars, slow)
        ma = sma(bars, sw["ma_mid"])
        if None in (r_fast, r_slow, b_fast, b_slow):
            rows.append({
                "sector": sector, "etf": etf, "status": "missing", "rank": None,
                "rs": None, "excess_fast": None, "excess_slow": None,
                "return_slow": r_slow, "above_ma50": None,
                "as_of": bars[-1].date.isoformat() if bars else None,
            })
            continue
        ex_fast, ex_slow = r_fast - b_fast, r_slow - b_slow
        rows.append({
            "sector": sector, "etf": etf, "status": "neutral", "rank": None,
            "rs": round(0.5 * ex_fast + 0.5 * ex_slow, 4),
            "excess_fast": round(ex_fast, 4), "excess_slow": round(ex_slow, 4),
            "return_slow": round(r_slow, 4),
            "above_ma50": bool(ma is not None and bars[-1].close > ma),
            "as_of": bars[-1].date.isoformat(),
        })

    ranked = sorted((r for r in rows if r["rs"] is not None), key=lambda r: r["rs"], reverse=True)
    k = max(1, math.ceil(len(ranked) * sw["sector_leading_share"])) if ranked else 0
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
        if len(ranked) >= 3:
            if i < k:
                r["status"] = "leading"
            elif i >= len(ranked) - k:
                r["status"] = "lagging"
    return ranked + [r for r in rows if r["rs"] is None]


def _vol_ratio(bench, n: int) -> tuple[float | None, float | None]:
    """Current n-day realized vol vs the median of its own rolling values
    over the available history (up to a year)."""
    current = realized_vol(bench, n)
    if current is None:
        return None, None
    history = bench[-TRADING_YEAR - 1 :]
    rolling = [
        v for i in range(n + 1, len(history) + 1, 5)
        if (v := realized_vol(history[:i], n)) is not None
    ]
    if len(rolling) < 6:
        return current, None
    base = median(rolling)
    return current, (current / base if base > 0 else None)


TRADING_YEAR = 252


def regime(book: BarBook, cfg: dict[str, Any], as_of: date,
           sectors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    sw = cfg["swing"]
    rcfg = sw["regime"]
    benchmark = cfg["benchmark_ticker"]
    bench = book.upto(benchmark, as_of)
    src = f"{PRICE_SOURCE} ({benchmark})"
    bar_date = bench[-1].date if bench else None
    signals: list[dict[str, Any]] = []

    close = bench[-1].close if bench else None
    ma_mid, ma_slow = sma(bench, sw["ma_mid"]), sma(bench, sw["ma_slow"])

    if close is not None and ma_slow is not None:
        d = close / ma_slow - 1
        signals.append(_signal(
            "trend_long", f"{benchmark} vs its 200-day average", 1 if d > 0 else -1, round(d, 4),
            f"{benchmark} closed {abs(d):.1%} {'above' if d > 0 else 'below'} its 200-day average "
            f"({close:.2f} vs {ma_slow:.2f}).", src, bar_date))
    else:
        signals.append(_signal("trend_long", f"{benchmark} vs its 200-day average", None, None,
                               "Fewer than 200 closes ingested.", src, bar_date))

    if close is not None and ma_mid is not None:
        d = close / ma_mid - 1
        signals.append(_signal(
            "trend_short", f"{benchmark} vs its 50-day average", 1 if d > 0 else -1, round(d, 4),
            f"{benchmark} closed {abs(d):.1%} {'above' if d > 0 else 'below'} its 50-day average.",
            src, bar_date))
    else:
        signals.append(_signal("trend_short", f"{benchmark} vs its 50-day average", None, None,
                               "Fewer than 50 closes ingested.", src, bar_date))

    if ma_mid is not None and ma_slow is not None:
        up = ma_mid > ma_slow
        signals.append(_signal(
            "ma_cross", "50-day vs 200-day average", 1 if up else -1, round(ma_mid / ma_slow - 1, 4),
            f"The 50-day average is {'above' if up else 'below'} the 200-day "
            f"({'uptrend' if up else 'downtrend'} structure).", src, bar_date))
    else:
        signals.append(_signal("ma_cross", "50-day vs 200-day average", None, None,
                               "Needs 200 closes.", src, bar_date))

    sectors = sectors if sectors is not None else sector_strength(book, cfg, as_of)
    measured = [s for s in sectors if s["above_ma50"] is not None]
    if len(measured) >= 3:
        share = sum(1 for s in measured if s["above_ma50"]) / len(measured)
        direction = 1 if share >= rcfg["breadth_high"] else -1 if share <= rcfg["breadth_low"] else 0
        signals.append(_signal(
            "breadth", "Breadth: sectors above their 50-day average", direction, round(share, 4),
            f"{sum(1 for s in measured if s['above_ma50'])} of {len(measured)} sector ETFs are above "
            f"their 50-day average.", f"{PRICE_SOURCE} (sector ETFs)", bar_date))
    else:
        signals.append(_signal("breadth", "Breadth: sectors above their 50-day average", None, None,
                               "Fewer than 3 sector ETFs with price history.",
                               f"{PRICE_SOURCE} (sector ETFs)", bar_date))

    vol, ratio = _vol_ratio(bench, rcfg["vol_window_bars"])
    if vol is not None and ratio is not None:
        direction = -1 if ratio >= rcfg["vol_high_ratio"] else 1 if ratio <= rcfg["vol_low_ratio"] else 0
        mood = {1: "calm", 0: "normal", -1: "stressed"}[direction]
        signals.append(_signal(
            "volatility", "Volatility stress", direction, round(ratio, 3),
            f"{rcfg['vol_window_bars']}-day realized volatility {vol:.1%} annualized, "
            f"{ratio:.2f}x its 1-year median ({mood}).", src, bar_date))
    else:
        signals.append(_signal("volatility", "Volatility stress", None, None,
                               "Not enough history for a volatility baseline.", src, bar_date))

    known = [s for s in signals if s["direction"] is not None]
    points = sum(s["direction"] for s in known)
    if len(known) < 3:
        label = "unknown"
    elif points >= rcfg["favorable_min_points"]:
        label = "favorable"
    elif points <= rcfg["defensive_max_points"]:
        label = "defensive"
    else:
        label = "neutral"
    # An unknown regime sizes like a neutral one: never full size on no data.
    policy = sw["regime_policy"]["neutral" if label == "unknown" else label]
    return {
        "as_of": bar_date.isoformat() if bar_date else None,
        "benchmark": benchmark,
        "regime": label,
        "points": points,
        "max_points": len(known),
        "signals": signals,
        "policy": {"long": policy["long"], "short": policy["short"]},
        "thresholds": {
            "favorable_min_points": rcfg["favorable_min_points"],
            "defensive_max_points": rcfg["defensive_max_points"],
        },
    }
