"""Middle of the funnel: per-ticker setups and trade plans.

A setup starts from the technical trend (the gate: price on the right side of
its 50-day average, averages stacked the same way, and relative strength vs
the benchmark agreeing). Then every other category votes for or against the
trade with its own source and date: sector strength, insiders (Form 4 open
market trades), congress (disclosed trades), fundamentals (sub-score).

A setup becomes an idea only if enough categories support it, the regime
allows that side, liquidity is adequate and (for shorts, by default) no
earnings report falls inside the holding window. Every refusal is recorded
with its reason — nothing is silently dropped.

Point-in-time: all inputs are filtered to what was knowable on `as_of`
(Form 4s on their filing date — or 2 days after the trade when unrecorded, congress trades on their
disclosure date, scores and fundamentals by their own timestamps)."""

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.filings import describe_items
from ..models import (
    DimTicker,
    FactCongressTrade,
    FactContract,
    FactFiling,
    FactFundamentals,
    FactInsiderTrade,
    Score,
)
from .bars import BarBook, atr, avg_dollar_volume, sma, window_return
from .market import PRICE_SOURCE

LOOKBACK_DAYS = 90
FORM4_FILING_LAG_DAYS = 2
CATEGORIES = ("technical", "sector", "insider", "congress", "fundamentals", "catalyst", "contracts")


@dataclass
class Context:
    """Non-price facts loaded once, filtered by date in memory."""

    sectors: dict[str, str | None] = field(default_factory=dict)
    insider: dict[str, list[FactInsiderTrade]] = field(default_factory=dict)
    congress: dict[str, list[FactCongressTrade]] = field(default_factory=dict)
    fundamentals: dict[str, list[FactFundamentals]] = field(default_factory=dict)
    scores: dict[str, list[Score]] = field(default_factory=dict)
    filings: dict[str, list[FactFiling]] = field(default_factory=dict)
    contracts: dict[str, list[FactContract]] = field(default_factory=dict)
    contracts_ingested: bool = False
    # Earliest record per source across the whole table: before it, "no
    # trades" means "not ingested that far back", not "nothing happened".
    since: dict[str, date] = field(default_factory=dict)

    @classmethod
    def load(cls, db: Session, tickers: list[str]) -> "Context":
        ctx = cls()
        ts = set(tickers)
        for dim in db.scalars(select(DimTicker).where(DimTicker.ticker.in_(ts))):
            ctx.sectors[dim.ticker] = dim.sector
        for t in db.scalars(select(FactInsiderTrade).where(
            FactInsiderTrade.ticker.in_(ts), FactInsiderTrade.code.in_(["P", "S"])
        )):
            ctx.insider.setdefault(t.ticker, []).append(t)
        for t in db.scalars(select(FactCongressTrade).where(
            FactCongressTrade.ticker.in_(ts), FactCongressTrade.tx_type.in_(["buy", "sell"])
        )):
            ctx.congress.setdefault(t.ticker, []).append(t)
        for f in db.scalars(select(FactFundamentals).where(
            FactFundamentals.ticker.in_(ts)).order_by(FactFundamentals.as_of)
        ):
            ctx.fundamentals.setdefault(f.ticker, []).append(f)
        for s in db.scalars(select(Score).where(Score.ticker.in_(ts)).order_by(Score.computed_at)):
            ctx.scores.setdefault(s.ticker, []).append(s)
        for f in db.scalars(select(FactFiling).where(FactFiling.ticker.in_(ts))
                            .order_by(FactFiling.filing_date)):
            ctx.filings.setdefault(f.ticker, []).append(f)
        ctx.contracts_ingested = db.scalar(select(FactContract.award_id).limit(1)) is not None
        from sqlalchemy import func

        for key, col in (("insider", FactInsiderTrade.transaction_date),
                         ("congress", func.coalesce(FactCongressTrade.disclosure_date,
                                                    FactCongressTrade.transaction_date)),
                         ("filings", FactFiling.filing_date)):
            first = db.scalar(select(func.min(col)))
            if first is not None:
                ctx.since[key] = first
        # Contracts are fetched by award activity in the last `ingest_days`
        # before each run, so coverage starts there — not at the oldest start
        # date found (multi-year contracts begun in 2020 show up in a 2026 run).
        first_run = db.scalar(select(func.min(FactContract.ingested_at)))
        if first_run is not None:
            from ..config import get_scoring_config

            days = ((get_scoring_config().get("swing") or {}).get("contracts") or {}).get("ingest_days", 365)
            ctx.since["contracts"] = first_run.date() - timedelta(days=days)
        for c in db.scalars(select(FactContract).where(FactContract.ticker.in_(ts))):
            ctx.contracts.setdefault(c.ticker, []).append(c)
        return ctx


def _sig(category: str, direction: int | None, label: str, detail: str,
         source: str, as_of: date | None, value: Any = None) -> dict[str, Any]:
    return {
        "category": category,
        "direction": direction,  # +1 bullish, -1 bearish, 0 neutral, None missing
        "label": label,
        "detail": detail,
        "value": value,
        "source": source,
        "as_of": as_of.isoformat() if as_of else None,
    }


def _end_of(d: date) -> datetime:
    return datetime.combine(d, time.max, tzinfo=timezone.utc)


def _technical(bars, bench, sw) -> tuple[dict[str, Any], dict[str, Any]]:
    close = bars[-1].close
    ma_fast, ma_mid, ma_slow = sma(bars, sw["ma_fast"]), sma(bars, sw["ma_mid"]), sma(bars, sw["ma_slow"])
    n = sw["rs_window_bars"]
    r, rb = window_return(bars, n), window_return(bench, n)
    rs = (r - rb) if r is not None and rb is not None else None
    stacked_up = ma_slow is None or (ma_mid is not None and ma_mid > ma_slow)
    stacked_down = ma_slow is None or (ma_mid is not None and ma_mid < ma_slow)

    direction = 0
    if ma_mid is not None and rs is not None:
        if close > ma_mid and stacked_up and rs > 0:
            direction = 1
        elif close < ma_mid and stacked_down and rs < 0:
            direction = -1
    parts = [f"close {close:.2f}"]
    if ma_mid is not None:
        parts.append(f"{'above' if close > ma_mid else 'below'} 50d avg {ma_mid:.2f}")
    if ma_slow is not None and ma_mid is not None:
        parts.append(f"50d {'above' if ma_mid > ma_slow else 'below'} 200d ({ma_slow:.2f})")
    elif ma_slow is None:
        parts.append("200d avg n/a (short history)")
    if rs is not None:
        parts.append(f"{rs:+.1%} vs benchmark over {n} sessions")
    label = {1: "Uptrend, leading the market", -1: "Downtrend, lagging the market",
             0: "No clean trend"}[direction]
    inputs = {
        "close": round(close, 4),
        "ma_fast": round(ma_fast, 4) if ma_fast else None,
        "ma_mid": round(ma_mid, 4) if ma_mid else None,
        "ma_slow": round(ma_slow, 4) if ma_slow else None,
        "rs_vs_benchmark": round(rs, 4) if rs is not None else None,
        "return_window": round(r, 4) if r is not None else None,
    }
    sig = _sig("technical", direction, label, "; ".join(parts) + ".",
               PRICE_SOURCE, bars[-1].date, inputs["rs_vs_benchmark"])
    return sig, inputs


def _sector(ticker: str, ctx: Context, sectors_by_name: dict[str, dict[str, Any]]) -> dict[str, Any]:
    name = ctx.sectors.get(ticker)
    if not name:
        return _sig("sector", None, "Sector unknown", "No sector on record for this ticker.",
                    "yfinance profile", None)
    row = sectors_by_name.get(name)
    if row is None or row["status"] == "missing":
        return _sig("sector", None, f"{name}: no sector ETF data",
                    "No mapped sector ETF with enough price history.", PRICE_SOURCE, None)
    as_of = date.fromisoformat(row["as_of"]) if row["as_of"] else None
    direction = {"leading": 1, "lagging": -1}.get(row["status"], 0)
    return _sig(
        "sector", direction, f"{name} sector {row['status']} (#{row['rank']})",
        f"{row['etf']} relative strength {row['rs']:+.1%} vs the benchmark "
        f"(1m {row['excess_fast']:+.1%}, 3m {row['excess_slow']:+.1%}).",
        f"{PRICE_SOURCE} ({row['etf']})", as_of, row["rs"])


def public_by(t: FactInsiderTrade) -> date:
    """When a Form 4 became public: its filing date when recorded, else the
    legal deadline (2 business days, approximated as calendar days)."""
    return t.filing_date or t.transaction_date + timedelta(days=FORM4_FILING_LAG_DAYS)


def _thresholds(cfg: dict[str, Any] | None) -> dict[str, Any]:
    defaults = {"insider_min_buy_value": 25000, "insider_min_sell_value": 250000,
                "insider_min_sellers": 2, "congress_min_net": 50000}
    return {**defaults, **(((cfg or {}).get("swing") or {}).get("signal_thresholds") or {})}


def _before_history(ctx: Context, key: str, as_of: date) -> bool:
    first = ctx.since.get(key)
    return first is not None and as_of < first


def _insider(ticker: str, ctx: Context, as_of: date, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if _before_history(ctx, "insider", as_of):
        return _sig("insider", None, "Insider data not ingested this far back",
                    f"Earliest Form 4 on record: {ctx.since['insider']}.", "SEC EDGAR Form 4", None)
    since = as_of - timedelta(days=LOOKBACK_DAYS)
    trades = [t for t in ctx.insider.get(ticker, [])
              if since <= t.transaction_date and public_by(t) <= as_of]
    buys = [t for t in trades if t.code == "P"]
    sells = [t for t in trades if t.code == "S" and not t.is_10b5_1]
    buy_val = sum(t.value or 0 for t in buys)
    sell_val = sum(t.value or 0 for t in sells)
    buyers = {t.insider_name for t in buys}
    sellers = {t.insider_name for t in sells}
    last = max((t.transaction_date for t in trades), default=None)
    src = "SEC EDGAR Form 4"
    th = _thresholds(cfg)
    if buys and buy_val >= sell_val and buy_val >= th["insider_min_buy_value"]:
        return _sig("insider", 1, f"{len(buyers)} insider buyer(s)",
                    f"Open-market buys ${buy_val:,.0f} vs discretionary sales ${sell_val:,.0f} "
                    f"in {LOOKBACK_DAYS} days.", src, last, round(buy_val - sell_val, 2))
    if (len(sellers) >= th["insider_min_sellers"] and sell_val > buy_val
            and sell_val >= th["insider_min_sell_value"]):
        return _sig("insider", -1, f"{len(sellers)} insiders selling",
                    f"Discretionary (non-10b5-1) sales ${sell_val:,.0f} vs buys ${buy_val:,.0f} "
                    f"in {LOOKBACK_DAYS} days.", src, last, round(buy_val - sell_val, 2))
    detail = ("No open-market insider trades" if not trades
              else f"Buys ${buy_val:,.0f}, discretionary sales ${sell_val:,.0f}: below the "
                   f"${th['insider_min_buy_value']:,.0f} buy / ${th['insider_min_sell_value']:,.0f} "
                   f"sell thresholds or mixed — no clear signal")
    return _sig("insider", 0, "No insider signal", f"{detail} in {LOOKBACK_DAYS} days.", src, last)


def _congress(ticker: str, ctx: Context, as_of: date, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if _before_history(ctx, "congress", as_of):
        return _sig("congress", None, "Congress data not ingested this far back",
                    f"Earliest disclosure on record: {ctx.since['congress']}.",
                    "Congressional disclosures (STOCK Act, lagging)", None)
    since = as_of - timedelta(days=LOOKBACK_DAYS)
    net = 0.0
    members: set[str] = set()
    last = None
    for t in ctx.congress.get(ticker, []):
        d = t.disclosure_date or t.transaction_date
        if not (since <= d <= as_of):
            continue
        low = t.amount_low or 0.0
        mid = (low + (t.amount_high or low)) / 2
        net += mid if t.tx_type == "buy" else -mid
        members.add(t.member)
        last = max(last, d) if last else d
    src = "Congressional disclosures (STOCK Act, lagging)"
    if not members:
        return _sig("congress", 0, "No congressional trades",
                    f"No disclosures in {LOOKBACK_DAYS} days.", src, None)
    floor = _thresholds(cfg)["congress_min_net"]
    direction = 1 if net >= floor else -1 if net <= -floor else 0
    return _sig("congress", direction,
                f"Net {'buying' if net > 0 else 'selling' if net < 0 else 'flat'} by {len(members)} member(s)",
                f"Net disclosed ~${net:,.0f} (range midpoints) in {LOOKBACK_DAYS} days"
                + ("." if direction else f" — below the ±${floor:,.0f} needed to vote."),
                src, last, round(net, 2))


def _fundamentals(ticker: str, ctx: Context, as_of: date) -> dict[str, Any]:
    cutoff = _end_of(as_of)
    score = None
    for s in ctx.scores.get(ticker, []):
        computed = s.computed_at if s.computed_at.tzinfo else s.computed_at.replace(tzinfo=timezone.utc)
        if computed <= cutoff:
            score = s
    comp = (score.components or {}).get("fundamentals") if score else None
    if not comp or comp.get("status") != "ok":
        return _sig("fundamentals", None, "Fundamentals sub-score unavailable",
                    "No fundamentals snapshot scored yet.", "yfinance fundamentals", None)
    value = comp.get("score")
    direction = 1 if value >= 60 else -1 if value <= 40 else 0
    data_as_of = comp.get("data_as_of")
    as_of_d = date.fromisoformat(str(data_as_of)[:10]) if data_as_of else score.computed_at.date()
    as_of_d = min(as_of_d, score.computed_at.date())  # never date a signal after it was scored
    return _sig("fundamentals", direction, f"Fundamentals {value:.0f}/100",
                "Sub-score from growth, margins, leverage and valuation (>=60 supportive, "
                "<=40 weak).", "yfinance fundamentals", as_of_d, round(value, 1))


def _catalyst(ticker: str, ctx: Context, book: BarBook, cfg: dict[str, Any],
              as_of: date) -> dict[str, Any]:
    """8-K catalysts, point-in-time on filing date. A recent red-flag item
    (restatement, delisting notice, impairment...) votes bearish; otherwise
    the price reaction to the latest earnings release (Item 2.02) votes in
    its own direction — post-earnings drift tends to follow the gap."""
    c = cfg["swing"]["catalysts"]
    all_filings = [f for f in ctx.filings.get(ticker, []) if f.filing_date <= as_of]
    src = "SEC EDGAR 8-K"
    if _before_history(ctx, "filings", as_of):
        return _sig("catalyst", None, "Filings not ingested this far back",
                    f"Earliest filing on record: {ctx.since['filings']}.", src, None)
    if not ctx.filings.get(ticker):
        return _sig("catalyst", None, "No SEC filings ingested",
                    "Run `ingest filings` to load the 8-K catalyst calendar.", src, None)
    recent_flags = [
        (f, item) for f in all_filings
        if f.form.startswith("8-K") and f.filing_date >= as_of - timedelta(days=c["lookback_days"])
        for item in describe_items(f.items) if item["polarity"] < 0
    ]
    if recent_flags:
        f, item = recent_flags[-1]
        return _sig("catalyst", -1, f"Red-flag 8-K: {item['label']}",
                    f"Item {item['code']} filed {f.filing_date.isoformat()} "
                    f"({len(recent_flags)} red-flag item(s) in {c['lookback_days']} days).",
                    f"{src} Item {item['code']}", f.filing_date)
    earnings = [f for f in all_filings if "2.02" in (f.items or "")
                and f.filing_date >= as_of - timedelta(days=c["earnings_reaction_days"])]
    if earnings:
        f = earnings[-1]
        bars = book.upto(ticker, as_of)
        before = [b for b in bars if b.date < f.filing_date]
        after = [b for b in bars if b.date > f.filing_date]
        if before and after:
            reaction = after[0].close / before[-1].close - 1
            th = c["reaction_threshold"]
            direction = 1 if reaction >= th else -1 if reaction <= -th else 0
            verdict = {1: "rallied on", -1: "sold off on", 0: "barely moved on"}[direction]
            return _sig("catalyst", direction, f"Stock {verdict} earnings",
                        f"Earnings 8-K (Item 2.02) filed {f.filing_date.isoformat()}: "
                        f"{reaction:+.1%} from the prior close to the next session's close "
                        f"(votes beyond ±{th:.0%}).",
                        f"{src} Item 2.02 + {PRICE_SOURCE}", after[0].date, round(reaction, 4))
        return _sig("catalyst", 0, "Earnings just released",
                    f"Item 2.02 filed {f.filing_date.isoformat()}; reaction not measurable yet.",
                    f"{src} Item 2.02", f.filing_date)
    return _sig("catalyst", 0, "No recent catalyst",
                f"No red-flag 8-K in {c['lookback_days']} days and no earnings release in "
                f"{c['earnings_reaction_days']}.", src, all_filings[-1].filing_date if all_filings else None)


def _contracts(ticker: str, ctx: Context, cfg: dict[str, Any], as_of: date) -> dict[str, Any]:
    """New federal contract awards (by start date) vs the company's size."""
    c = cfg["swing"].get("contracts") or {}
    src = "USAspending.gov contract awards"
    if not ctx.contracts_ingested:
        return _sig("contracts", None, "Federal contracts not ingested",
                    "Run `ingest contracts` (USAspending.gov, keyless).", src, None)
    if _before_history(ctx, "contracts", as_of):
        return _sig("contracts", None, "Contracts not ingested this far back",
                    f"Earliest award on record: {ctx.since['contracts']}.", src, None)
    since = as_of - timedelta(days=c.get("lookback_days", 90))
    awards = [a for a in ctx.contracts.get(ticker, [])
              if a.start_date and since <= a.start_date <= as_of and (a.amount or 0) > 0]
    if not awards:
        return _sig("contracts", 0, "No new federal contracts",
                    f"No new contract awards in {c.get('lookback_days', 90)} days.", src, None)
    total = sum(a.amount for a in awards)
    last = max(a.start_date for a in awards)
    # Company size only scales materiality and moves slowly: a snapshot taken
    # up to a week after as_of (e.g. a weekend ingest) is acceptable here.
    snaps = [f for f in ctx.fundamentals.get(ticker, [])
             if f.as_of <= as_of + timedelta(days=7) and f.market_cap]
    mcap = snaps[-1].market_cap if snaps else None
    agencies = sorted({a.agency for a in awards if a.agency})[:3]
    detail = (f"{len(awards)} new award(s) worth ${total:,.0f}"
              + (f" from {', '.join(agencies)}" if agencies else "") + ".")
    if not mcap:
        return _sig("contracts", 0, f"${total / 1e6:,.1f}M in new contracts",
                    detail + " Market cap unknown, so materiality can't be judged.", src, last, total)
    share = total / mcap
    material = share >= c.get("material_pct_of_market_cap", 0.005)
    return _sig("contracts", 1 if material else 0,
                f"${total / 1e6:,.1f}M in new contracts ({share:.2%} of market cap)",
                detail + (" Material for a company this size." if material
                          else " Small relative to the company's size."), src, last, round(share, 5))


def _earnings(ticker: str, ctx: Context, as_of: date, window: int) -> date | None:
    snaps = [f for f in ctx.fundamentals.get(ticker, []) if f.as_of <= as_of]
    if not snaps or snaps[-1].next_earnings_date is None:
        return None
    nxt = snaps[-1].next_earnings_date
    return nxt if as_of < nxt <= as_of + timedelta(days=window) else None


def _short_interest(ticker: str, ctx: Context, as_of: date, sw: dict[str, Any]) -> dict[str, Any] | None:
    """Crowded-short check from the latest snapshot knowable on as_of."""
    cfg = sw.get("short_interest") or {}
    snaps = [f for f in ctx.fundamentals.get(ticker, []) if f.as_of <= as_of
             and (f.short_pct_float is not None or f.days_to_cover is not None)]
    if not snaps or not cfg:
        return None
    f = snaps[-1]
    pct, dtc = f.short_pct_float, f.days_to_cover
    squeeze = ((pct is not None and pct >= cfg["squeeze_pct_float"])
               or (dtc is not None and dtc >= cfg["squeeze_days_to_cover"]))
    crowded = squeeze or (pct is not None and pct >= cfg["crowded_pct_float"])
    if not crowded:
        return None
    parts = []
    if pct is not None:
        parts.append(f"{pct:.0%} of the float sold short")
    if dtc is not None:
        parts.append(f"{dtc:.1f} days to cover")
    when = f.short_interest_date or f.as_of
    return {
        "squeeze": squeeze,
        "warning": {
            "id": "short_squeeze" if squeeze else "crowded_short",
            "label": "Short-squeeze risk" if squeeze else "Crowded short",
            "detail": f"{', '.join(parts).capitalize()} (settlement {when.isoformat()}): "
                      f"sharp rallies on short covering are possible.",
            "source": "FINRA short interest via yfinance",
        },
    }


def evaluate(ticker: str, book: BarBook, ctx: Context, cfg: dict[str, Any], as_of: date,
             regime: dict[str, Any], sectors: list[dict[str, Any]]) -> dict[str, Any]:
    """Full setup evaluation for one ticker. Returns a dict with `status`:
    'idea' (plan attached) or the reason it is not one."""
    sw = cfg["swing"]
    bars = book.upto(ticker, as_of)
    bench = book.upto(cfg["benchmark_ticker"], as_of)
    base = {"ticker": ticker, "as_of": bars[-1].date.isoformat() if bars else None}
    if len(bars) < sw["min_history"]:
        return {**base, "status": "insufficient_history", "side": None,
                "reason": f"{len(bars)} closes, need {sw['min_history']}."}
    if bars[-1].date < as_of - timedelta(days=5):
        return {**base, "status": "stale_prices", "side": None,
                "reason": f"Last price {bars[-1].date.isoformat()} is stale."}

    from ..dataquality import gate_issues

    bad = gate_issues(bars)
    if bad:
        return {**base, "status": "data_quality", "side": None,
                "reason": f"Data-quality error: {bad[-1]['detail']} See Data health."}

    tech, inputs = _technical(bars, bench, sw)
    if tech["direction"] == 0:
        return {**base, "status": "no_trend", "side": None, "reason": tech["detail"],
                "signals": [tech]}
    side = "long" if tech["direction"] == 1 else "short"
    sign = tech["direction"]

    sectors_by_name = {s["sector"]: s for s in sectors}
    signals = [
        tech,
        _sector(ticker, ctx, sectors_by_name),
        _insider(ticker, ctx, as_of, cfg),
        _congress(ticker, ctx, as_of, cfg),
        _fundamentals(ticker, ctx, as_of),
        _catalyst(ticker, ctx, book, cfg, as_of),
        _contracts(ticker, ctx, cfg, as_of),
    ]
    for s in signals:
        s["stance"] = (None if s["direction"] is None
                       else "pro" if s["direction"] * sign > 0
                       else "con" if s["direction"] * sign < 0 else "neutral")
    # The technical signal picked the side, so it is the gate, not a vote:
    # counting it would make every setup start with one free "pro".
    votes = [s for s in signals if s["category"] != "technical"]
    support = sum(1 for s in votes if s["stance"] == "pro")
    against = sum(1 for s in votes if s["stance"] == "con")
    net_support = support - against
    missing = [s["category"] for s in votes if s["direction"] is None]

    out: dict[str, Any] = {**base, "side": side, "signals": signals, "support": support,
                           "against": against, "net_support": net_support, "missing": missing}

    warnings: list[dict[str, Any]] = []
    a = atr(bars, sw["atr_period"])
    adv = avg_dollar_volume(bars, 20)
    if a is None or a <= 0:
        return {**out, "status": "no_atr", "reason": "ATR unavailable."}
    if adv is not None and adv < sw["min_avg_dollar_volume"]:
        return {**out, "status": "illiquid",
                "reason": f"20-day average dollar volume ${adv:,.0f} is below "
                          f"${sw['min_avg_dollar_volume']:,.0f}."}

    earnings = _earnings(ticker, ctx, as_of, sw["earnings"]["window_days"])
    if earnings:
        warnings.append({"id": "earnings", "label": f"Earnings on {earnings.isoformat()}",
                         "detail": "An earnings report inside the holding window can gap the "
                                   "price through the stop.", "source": "yfinance calendar"})
        if sw["earnings"][f"avoid_{side}"]:
            return {**out, "status": "earnings_blackout", "warnings": warnings,
                    "reason": f"Earnings on {earnings.isoformat()} — {side}s skip the event by rule."}

    si = _short_interest(ticker, ctx, as_of, sw)
    if si:
        warnings.append(si["warning"])
        if side == "short" and si["squeeze"]:
            return {**out, "status": "squeeze_risk", "warnings": warnings,
                    "reason": si["warning"]["detail"] + " Shorts skip squeeze candidates by rule."}

    if inputs["ma_fast"] and abs(bars[-1].close - inputs["ma_fast"]) > 3 * a:
        warnings.append({"id": "extended", "label": "Extended from the 20-day average",
                         "detail": f"Price is more than 3 ATR from the 20-day average "
                                   f"({inputs['ma_fast']:.2f}) — chasing risk; a pullback entry "
                                   f"would be cheaper.", "source": PRICE_SOURCE})

    mult = regime["policy"][side]
    if mult <= 0:
        return {**out, "warnings": warnings, "status": "regime_blocked",
                "reason": f"{side.capitalize()}s are switched off in a {regime['regime']} regime."}
    if net_support < sw["min_net_support"]:
        return {**out, "warnings": warnings, "status": "weak_support",
                "reason": f"Net support {net_support} (pro {support}, con {against}); "
                          f"need {sw['min_net_support']}."}

    plan = build_plan(side, bars[-1].close, a, mult, cfg)
    if plan["shares"] < 1:
        return {**out, "warnings": warnings, "status": "too_small",
                "reason": "The risk budget buys less than one share at this stop distance."}
    plan["inputs"] = {**inputs, "atr": round(a, 4),
                      "avg_dollar_volume_20d": round(adv, 0) if adv is not None else None}
    ma_mid = inputs["ma_mid"]
    plan["invalidation"] = (
        f"Stop at {plan['stop']:.2f}, or a daily close {'below' if side == 'long' else 'above'} "
        f"the 50-day average (now {ma_mid:.2f}) — the trend thesis is then broken. "
        f"Time stop after {sw['max_holding_days']} sessions."
    )
    return {**out, "warnings": warnings, "status": "idea", "plan": plan}


def build_plan(side: str, entry: float, atr_value: float, regime_mult: float,
               cfg: dict[str, Any]) -> dict[str, Any]:
    """Stop, target and position size from the rules in scoring.yaml.

    risk budget = account x risk% x regime multiplier (x short multiplier)
    shares      = floor(risk budget / stop distance), capped by max position %
    """
    sw = cfg["swing"]
    sign = 1 if side == "long" else -1
    risk_ps = sw["stop_atr_multiple"] * atr_value
    stop = entry - sign * risk_ps
    target = entry + sign * sw["target_r_multiple"] * risk_ps
    account = float(sw["account_size"])
    side_mult = sw["short_risk_multiplier"] if side == "short" else 1.0
    budget = account * sw["risk_per_trade_pct"] * regime_mult * side_mult
    shares = math.floor(budget / risk_ps) if risk_ps > 0 else 0
    cap_pct = sw["max_position_pct_short"] if side == "short" else sw["max_position_pct"]
    cap_shares = math.floor(account * cap_pct / entry) if entry > 0 else 0
    capped = shares > cap_shares
    shares = min(shares, cap_shares)
    return {
        "side": side,
        "entry": round(entry, 2),
        "stop": round(stop, 2),
        "target": round(target, 2),
        "risk_per_share": round(risk_ps, 4),
        "shares": shares,
        "risk_amount": round(shares * risk_ps, 2),
        "position_value": round(shares * entry, 2),
        "reward_risk": float(sw["target_r_multiple"]),
        "sizing": {
            "account_size": account,
            "risk_per_trade_pct": sw["risk_per_trade_pct"],
            "regime_multiplier": regime_mult,
            "side_multiplier": side_mult,
            "risk_budget": round(budget, 2),
            "stop_atr_multiple": sw["stop_atr_multiple"],
            "max_position_pct": cap_pct,
            "capped_by_max_position": capped,
        },
        "entry_note": "Reference entry is the last close; a real fill happens at the next open.",
    }
