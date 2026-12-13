"""Automatic data-quality checks: the gate between "ingested" and "trusted".

Price checks are pure functions of a bar list, so the swing layer can run
them point-in-time on the bars it is about to use (a ticker with an error is
refused, never silently traded on). The data-health report adds cross-source
checks: stale series, the yfinance earnings calendar vs the 8-K that actually
announced earnings, and the last status of every ingestion source.

Severity: 'error' = do not use these numbers; 'warning' = usable, look twice."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_scoring_config
from .ingestion import targets
from .models import FactFiling, FactFundamentals, FactMacro, FactPriceAlt, IngestionRun
from .swing.bars import Bar, BarBook

JUMP_THRESHOLD = 0.25          # |close-to-close move| that needs a second look
SPLIT_RATIOS = (2, 3, 4, 5, 8, 10, 20)
SPLIT_TOLERANCE = 0.03
MAX_GAP_DAYS = 5               # calendar days between bars (weekend + holiday = 4)
ZERO_VOLUME_STREAK = 3
STALE_DAYS = 5
MACRO_STALE_DAYS = 7
CHECK_WINDOW = 60              # bars inspected by the point-in-time gate


def _issue(issue_id: str, severity: str, detail: str, on: date | None = None) -> dict[str, Any]:
    return {"id": issue_id, "severity": severity, "detail": detail,
            "date": on.isoformat() if on else None}


def _split_like(ratio: float) -> int | None:
    for r in SPLIT_RATIOS:
        for target in (r, 1 / r):
            if abs(ratio / target - 1) <= SPLIT_TOLERANCE:
                return r
    return None


def bar_issues(bars: list[Bar], reference_date: date | None = None) -> list[dict[str, Any]]:
    """Problems in a bar series (ascending). reference_date = the latest
    session the market had (e.g. the benchmark's last bar) for staleness."""
    issues: list[dict[str, Any]] = []
    if not bars:
        return [_issue("no_prices", "error", "No price history ingested.")]

    for b in bars:
        if b.close <= 0 or b.high < b.low or not (b.low * 0.999 <= b.close <= b.high * 1.001):
            issues.append(_issue("bad_ohlc", "error",
                                 f"Inconsistent bar: O {b.open} H {b.high} L {b.low} C {b.close}.", b.date))

    for prev, cur in zip(bars, bars[1:]):
        gap = (cur.date - prev.date).days
        if gap > MAX_GAP_DAYS:
            issues.append(_issue("gap", "warning",
                                 f"{gap} calendar days without a bar ({prev.date} → {cur.date}).", cur.date))
        if prev.close > 0:
            ratio = cur.close / prev.close
            if abs(ratio - 1) >= JUMP_THRESHOLD:
                split = _split_like(ratio)
                if split:
                    issues.append(_issue(
                        "split_like_jump", "error",
                        f"Close moved {ratio - 1:+.0%} in one session — looks like an unadjusted "
                        f"{split}:1 split (or reverse split). Levels and indicators would be wrong.",
                        cur.date))
                else:
                    issues.append(_issue(
                        "price_jump", "warning",
                        f"Close moved {ratio - 1:+.0%} in one session — real news or a bad print; "
                        f"check before trusting indicators.", cur.date))

    streak = 0
    for b in bars:
        streak = streak + 1 if b.volume <= 0 else 0
        if streak == ZERO_VOLUME_STREAK:
            issues.append(_issue("zero_volume", "warning",
                                 f"{ZERO_VOLUME_STREAK}+ sessions with zero volume.", b.date))

    if reference_date and (reference_date - bars[-1].date).days > STALE_DAYS:
        issues.append(_issue("stale_prices", "error",
                             f"Last bar {bars[-1].date} vs market {reference_date}: prices are stale.",
                             bars[-1].date))
    return issues


def gate_issues(bars: list[Bar]) -> list[dict[str, Any]]:
    """Errors in the recent window only — what the swing layer refuses on."""
    return [i for i in bar_issues(bars[-CHECK_WINDOW:]) if i["severity"] == "error"]


def earnings_calendar_issues(db: Session, ticker: str) -> list[dict[str, Any]]:
    """Cross-source check: the yfinance calendar's predicted date vs the
    8-K Item 2.02 that actually announced earnings."""
    issues = []
    filings = db.scalars(select(FactFiling).where(
        FactFiling.ticker == ticker, FactFiling.items.like("%2.02%"))).all()
    snaps = db.scalars(select(FactFundamentals).where(
        FactFundamentals.ticker == ticker, FactFundamentals.next_earnings_date.is_not(None))
        .order_by(FactFundamentals.as_of)).all()
    for f in filings:
        predicted = [s.next_earnings_date for s in snaps if s.as_of < f.filing_date
                     and abs((s.next_earnings_date - f.filing_date).days) <= 30]
        if predicted and abs((predicted[-1] - f.filing_date).days) > 3:
            issues.append(_issue(
                "earnings_date_mismatch", "warning",
                f"Calendar predicted earnings on {predicted[-1]}, the 8-K came on "
                f"{f.filing_date} — treat the yfinance calendar with care.", f.filing_date))
    latest = snaps[-1] if snaps else None
    if latest and latest.next_earnings_date < date.today() - timedelta(days=3):
        issues.append(_issue("earnings_date_stale", "warning",
                             f"Next earnings date {latest.next_earnings_date} is in the past — "
                             f"refresh fundamentals.", latest.next_earnings_date))
    return issues


def cross_source_issues(bars: list[Bar], alt: dict[date, float], max_diff: float,
                        source: str = "tiingo") -> list[dict[str, Any]]:
    """Compare our (yfinance) adjusted closes with a second source's adjusted
    closes on the same dates. One warning summarizing all disagreeing days."""
    bad = []
    for b in bars:
        other = alt.get(b.date)
        if other and b.close:
            diff = abs(b.close - other) / other
            if diff > max_diff:
                bad.append((b.date, b.close, other, diff))
    if not bad:
        return []
    worst = max(bad, key=lambda x: x[3])
    return [_issue(
        "source_disagreement", "warning",
        f"{len(bad)} day(s) where the yfinance close differs from {source.capitalize()} by more than "
        f"{max_diff:.0%} — worst {worst[0]}: {worst[1]:.2f} vs {worst[2]:.2f} ({worst[3]:.1%}). "
        f"Check for a missed split/dividend adjustment before trusting signals.", bad[-1][0])]


def _alt_closes(db: Session, ticker: str) -> dict[date, float]:
    return {d: c for d, c in db.execute(
        select(FactPriceAlt.date, FactPriceAlt.adj_close).where(
            FactPriceAlt.ticker == ticker, FactPriceAlt.adj_close.is_not(None)))}


def report(db: Session) -> dict[str, Any]:
    cfg = get_scoring_config()
    benchmark = cfg["benchmark_ticker"]
    etfs = list((cfg.get("swing") or {}).get("sector_etfs", {}).values())
    universe = targets.target_tickers(db)
    book = BarBook.load(db, [*universe, benchmark, *etfs])
    market_date = book.last_date(benchmark)

    max_diff = float((cfg.get("data_quality") or {}).get("cross_check_max_diff", 0.02))
    cross_checked = 0
    rows = []
    for ticker in [*universe, benchmark, *etfs]:
        bars = book.upto(ticker, date.max)
        issues = bar_issues(bars, market_date)
        alt = _alt_closes(db, ticker)
        if alt:
            cross_checked += 1
            issues += cross_source_issues(bars, alt, max_diff)
        if ticker in universe:
            issues += earnings_calendar_issues(db, ticker)
        severities = {i["severity"] for i in issues}
        status = "error" if "error" in severities else "warning" if severities else "ok"
        rows.append({
            "ticker": ticker,
            "role": "tracked" if ticker in universe else "market",
            "status": status,
            "last_bar": book.last_date(ticker),
            "issues": issues,
        })

    macro = []
    for sid, last in db.execute(select(FactMacro.series_id, func.max(FactMacro.date))
                                .group_by(FactMacro.series_id)):
        stale = (date.today() - last).days > MACRO_STALE_DAYS
        macro.append({"series_id": sid, "last_date": last, "status": "warning" if stale else "ok"})

    latest_runs = {}
    for run in db.scalars(select(IngestionRun).order_by(IngestionRun.started_at)):
        latest_runs[run.source] = run
    sources = [{
        "source": r.source, "status": r.status, "started_at": r.started_at,
        "rows_upserted": r.rows_upserted,
        "error": r.error.splitlines()[0] if r.error else None,
    } for r in sorted(latest_runs.values(), key=lambda r: r.source)]

    order = {"error": 0, "warning": 1, "ok": 2}
    rows.sort(key=lambda r: (order[r["status"]], r["role"], r["ticker"]))
    return {
        "market_date": market_date,
        "summary": {s: sum(1 for r in rows if r["status"] == s) for s in ("ok", "warning", "error")},
        "tickers": rows,
        "macro": macro,
        "sources": sources,
        "cross_check": {"source": "tiingo", "tickers_checked": cross_checked, "max_diff": max_diff},
    }
