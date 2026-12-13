"""Risk flags: red-flag conditions computed on read from already-ingested
data. A bullish score can coexist with real warning signs — these make them
impossible to miss. Severity: 'warning' (worth knowing) or 'serious' (should
change how much you trust the bullish case)."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ingestion.filings import describe_items
from .models import FactCongressTrade, FactFiling, FactInsiderTrade, FactFundamentals, FactPrice
from .screener import cash_runway_quarters

WINDOW_DAYS = 90


def _flag(flag_id: str, severity: str, label: str, detail: str) -> dict[str, str]:
    return {"id": flag_id, "severity": severity, "label": label, "detail": detail}


def risk_flags(db: Session, ticker: str, today: date | None = None) -> list[dict[str, Any]]:
    today = today or date.today()
    window_start = today - timedelta(days=WINDOW_DAYS)
    flags: list[dict[str, Any]] = []

    # Insider selling cluster: discretionary (non-10b5-1) sales by several
    # insiders, above the same size floors the swing layer uses. Pre-planned
    # sales carry no timing information and are excluded, as in the score.
    # Insider selling is a weak signal on its own (taxes, diversification):
    # "warning" by default, "serious" only when many insiders sell at once.
    from .config import get_scoring_config

    th = ((get_scoring_config().get("swing") or {}).get("signal_thresholds") or {})
    min_value = th.get("insider_min_sell_value", 250000)
    min_sellers = th.get("insider_min_sellers", 2)
    insider_trades = db.scalars(
        select(FactInsiderTrade).where(
            FactInsiderTrade.ticker == ticker,
            FactInsiderTrade.code.in_(["P", "S"]),
            FactInsiderTrade.transaction_date >= window_start,
        )
    ).all()
    insider_trades = [t for t in insider_trades if t.filing_date is None or t.filing_date <= today]
    discretionary = [t for t in insider_trades if t.code == "S" and not t.is_10b5_1]
    planned = sum(1 for t in insider_trades if t.code == "S" and t.is_10b5_1)
    sellers = {t.insider_name for t in discretionary if t.insider_name}
    sell_dollars = sum(t.value or 0 for t in discretionary)
    buy_dollars = sum(t.value or 0 for t in insider_trades if t.code == "P")
    if len(sellers) >= min_sellers and sell_dollars > buy_dollars and sell_dollars >= min_value:
        flags.append(_flag(
            "insider_selling_cluster", "serious" if len(sellers) >= 3 else "warning",
            "Insider selling cluster",
            f"{len(sellers)} insiders sold a net ${sell_dollars - buy_dollars:,.0f} outside "
            f"pre-planned 10b5-1 programs in the last {WINDOW_DAYS} days (Form 4)"
            + (f"; {planned} planned sale(s) excluded." if planned else "."),
        ))

    # Congressional net selling in the window
    congress = db.scalars(
        select(FactCongressTrade).where(
            FactCongressTrade.ticker == ticker,
            FactCongressTrade.tx_type.in_(["buy", "sell"]),
        )
    ).all()
    net = 0.0
    for t in congress:
        signal_date = t.disclosure_date or t.transaction_date
        if signal_date < window_start or signal_date > today:
            continue
        mid = (t.amount_low or 0) + ((t.amount_high or t.amount_low or 0) - (t.amount_low or 0)) / 2
        net += mid if t.tx_type == "buy" else -mid
    if net < 0:
        flags.append(_flag(
            "congress_net_selling", "warning",
            "Congress net selling",
            f"Members of Congress disclosed roughly ${abs(net):,.0f} more sells than buys "
            f"in the last {WINDOW_DAYS} days (lagging data).",
        ))

    # Price trend: below 200-day MA / deep drawdown from 52-week high
    closes = [
        r.close
        for r in db.execute(
            select(FactPrice.date, FactPrice.close)
            .where(FactPrice.ticker == ticker, FactPrice.close.is_not(None))
            .order_by(FactPrice.date.desc())
            .limit(260)
        ).all()
    ]
    if len(closes) >= 200:
        ma200 = sum(closes[:200]) / 200
        if closes[0] < ma200:
            flags.append(_flag(
                "below_200dma", "warning",
                "Below 200-day average",
                f"Last close ${closes[0]:,.2f} is {(1 - closes[0] / ma200) * 100:.0f}% below "
                "the 200-day moving average — the long-term trend is down.",
            ))
    if closes:
        high = max(closes)
        drawdown = 1 - closes[0] / high
        if drawdown > 0.30:
            flags.append(_flag(
                "deep_drawdown", "serious",
                "Deep drawdown",
                f"Price is {drawdown * 100:.0f}% below its 52-week high of ${high:,.2f}.",
            ))

    # Cash burn: negative operating cash flow with short runway
    snapshot = db.scalar(
        select(FactFundamentals)
        .where(FactFundamentals.ticker == ticker)
        .order_by(FactFundamentals.as_of.desc())
        .limit(1)
    )
    # Earnings within two weeks: a scheduled binary event that can invalidate
    # any research done today.
    if (
        snapshot is not None
        and snapshot.next_earnings_date is not None
        and today <= snapshot.next_earnings_date <= today + timedelta(days=14)
    ):
        flags.append(_flag(
            "earnings_soon", "warning",
            "Earnings soon",
            f"Next earnings report is scheduled for {snapshot.next_earnings_date} — "
            "expect a sharp move either way; research done today may be stale next week.",
        ))

    from .config import get_scoring_config

    crowded = (get_scoring_config().get("swing", {}).get("short_interest", {})
               .get("crowded_pct_float", 0.10))
    if snapshot is not None and snapshot.short_pct_float is not None and snapshot.short_pct_float >= crowded:
        dtc = f", {snapshot.days_to_cover:.1f} days to cover" if snapshot.days_to_cover else ""
        flags.append(_flag(
            "crowded_short", "warning",
            "Crowded short",
            f"{snapshot.short_pct_float:.0%} of the float is sold short{dtc} "
            f"(settlement {snapshot.short_interest_date or snapshot.as_of}) — "
            "expect violent moves both ways.",
        ))

    if snapshot is not None:
        runway = cash_runway_quarters(
            float(snapshot.total_cash) if snapshot.total_cash is not None else None,
            float(snapshot.quarterly_operating_cashflow)
            if snapshot.quarterly_operating_cashflow is not None
            else None,
        )
        if runway is not None and runway != float("inf") and runway < 4:
            flags.append(_flag(
                "short_cash_runway", "serious",
                "Short cash runway",
                f"At the current burn rate the company has ~{runway:.1f} quarters of cash "
                "left — dilution or debt risk.",
            ))

    # 8-K red flags: restatement, delisting notice, bankruptcy, impairment...
    filings = db.scalars(
        select(FactFiling).where(
            FactFiling.ticker == ticker,
            FactFiling.form.like("8-K%"),
            FactFiling.filing_date >= window_start,
            FactFiling.filing_date <= today,
        ).order_by(FactFiling.filing_date.desc())
    ).all()
    seen: set[str] = set()
    for f in filings:
        for item in describe_items(f.items):
            if item["polarity"] >= 0 or item["code"] in seen:
                continue
            seen.add(item["code"])
            flags.append(_flag(
                f"8k_{item['code'].replace('.', '_')}",
                "serious" if item["kind"] == "serious" else "warning",
                item["label"],
                f"8-K Item {item['code']} filed {f.filing_date} (SEC EDGAR).",
            ))

    return flags
