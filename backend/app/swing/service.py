"""Swing pipeline orchestration and the daily brief.

run_daily(): grade open ideas -> regime -> sectors -> setups -> new ideas.
brief(): read-only snapshot for the after-close brief (JSON + markdown)."""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import get_scoring_config
from ..ingestion import targets
from ..ingestion.filings import describe_items
from ..models import Alert, FactFiling, FactFundamentals, FactMacro, SwingBriefArchive, SwingIdea, SwingIdeaOutcome
from . import ideas as ideas_mod
from .bars import BarBook
from .market import regime as compute_regime
from .market import sector_etfs, sector_strength
from .setups import Context, evaluate

logger = logging.getLogger(__name__)

ALERT_RECENT_DAYS = 3
EVENTS_LOOKAHEAD_DAYS = 7  # ~5 sessions


def universe(db: Session) -> list[str]:
    """Tickers that can produce setups: the scoring targets plus any ticker
    with an open idea (so it keeps being graded)."""
    open_tickers = [i.ticker for i in ideas_mod.open_ideas(db)]
    return list(dict.fromkeys([*targets.target_tickers(db), *open_tickers]))


def _market_tickers(cfg: dict[str, Any]) -> list[str]:
    return [cfg["benchmark_ticker"], *sector_etfs(cfg).values()]


def load_macro(db: Session) -> dict[str, list[tuple[date, float]]]:
    macro: dict[str, list[tuple[date, float]]] = {}
    for r in db.execute(select(FactMacro.series_id, FactMacro.date, FactMacro.value)
                        .order_by(FactMacro.series_id, FactMacro.date)):
        macro.setdefault(r.series_id, []).append((r.date, r.value))
    return macro


def load(db: Session, cfg: dict[str, Any], tickers: list[str]) -> tuple[BarBook, Context]:
    book = BarBook.load(db, [*tickers, *_market_tickers(cfg)])
    book.macro = load_macro(db)
    return book, Context.load(db, tickers)


def default_as_of(book: BarBook, cfg: dict[str, Any]) -> date:
    return book.last_date(cfg["benchmark_ticker"]) or date.today()


def scan(db: Session, book: BarBook, ctx: Context, cfg: dict[str, Any], as_of: date,
         tickers: list[str]) -> dict[str, Any]:
    sectors = sector_strength(book, cfg, as_of)
    reg = compute_regime(book, cfg, as_of, sectors, book.macro)
    setups = [evaluate(t, book, ctx, cfg, as_of, reg, sectors) for t in tickers]
    return {"as_of": as_of, "regime": reg, "sectors": sectors, "setups": setups}


def portfolio_refusal(setup: dict[str, Any], open_ideas: list[Any], sectors: dict[str, str | None],
                      cfg: dict[str, Any]) -> tuple[str, str] | None:
    """(status, reason) when adding this idea would break the portfolio
    limits in swing.portfolio, else None. Works on live SwingIdea rows and
    on the backtest's in-memory ideas alike."""
    pf = cfg["swing"].get("portfolio") or {}
    account = float(cfg["swing"]["account_size"])
    cap = pf.get("max_open_risk_pct")
    if cap is not None:
        open_risk = sum(getattr(i, "risk_amount", 0.0) or 0.0 for i in open_ideas)
        new_risk = setup["plan"]["risk_amount"]
        if open_risk + new_risk > account * cap + 1e-9:
            return ("portfolio_full",
                    f"Open risk {open_risk:,.0f} + {new_risk:,.0f} would exceed the "
                    f"{cap:.0%} of account cap ({account * cap:,.0f}).")
    per_sector = pf.get("max_ideas_per_sector")
    sector = sectors.get(setup["ticker"])
    if per_sector is not None and sector:
        same = sum(1 for i in open_ideas if sectors.get(i.ticker) == sector)
        if same >= per_sector:
            return ("sector_full", f"Already {same} open idea(s) in {sector} "
                                   f"(limit {per_sector}): correlated bets.")
    return None


def run_daily(db: Session, as_of: date | None = None, cfg: dict[str, Any] | None = None,
              alerts: bool = True) -> dict[str, Any]:
    cfg = cfg or get_scoring_config()
    tickers = universe(db)
    book, ctx = load(db, cfg, tickers)
    as_of = as_of or default_as_of(book, cfg)

    closed = ideas_mod.update_outcomes(db, book, cfg, as_of)
    result = scan(db, book, ctx, cfg, as_of, tickers)
    open_list = list(ideas_mod.open_ideas(db))
    busy = {i.ticker for i in open_list}
    created: list[SwingIdea] = []
    # strongest support first, so limited risk budget goes to the best setups
    candidates = sorted((x for x in result["setups"] if x["status"] == "idea"),
                        key=lambda x: -x.get("net_support", 0))
    for setup in candidates:
        if setup["ticker"] in busy:
            setup["status"] = "already_open"
            setup["reason"] = "An idea on this ticker is still open."
            continue
        refusal = portfolio_refusal(setup, open_list, ctx.sectors, cfg)
        if refusal:
            setup["status"], setup["reason"] = refusal
            continue
        exists = db.scalar(select(SwingIdea.id).where(
            SwingIdea.ticker == setup["ticker"], SwingIdea.side == setup["side"],
            SwingIdea.created_on == as_of))
        if exists:
            continue
        idea = ideas_mod.create_idea(db, setup, result["regime"], as_of)
        created.append(idea)
        open_list.append(idea)
        busy.add(setup["ticker"])
    db.commit()

    if alerts:
        _alert_new_ideas(db, created, as_of)
        archive_brief(db, cfg)
    logger.info("swing: %s regime on %s, %d new ideas, %d closed",
                result["regime"]["regime"], as_of, len(created), len(closed))
    return {"as_of": as_of, "regime": result["regime"]["regime"],
            "created": [i.id for i in created], "closed": [i.id for i in closed]}


def replay(db: Session, start: date, end: date, cfg: dict[str, Any] | None = None) -> int:
    """Run the daily pipeline for every benchmark session in [start, end],
    point-in-time. Used by the demo seed; also a crude walk-forward check."""
    cfg = cfg or get_scoring_config()
    book = BarBook.load(db, [cfg["benchmark_ticker"]])
    days = [b.date for b in book.upto(cfg["benchmark_ticker"], end) if b.date >= start]
    for d in days:
        run_daily(db, as_of=d, cfg=cfg, alerts=False)
    return len(days)


def _alert_new_ideas(db: Session, created: list[SwingIdea], as_of: date) -> None:
    if not created or as_of < date.today() - timedelta(days=ALERT_RECENT_DAYS):
        return
    from ..alerts import _push_webhook

    new = []
    for idea in created:
        key = f"swing_idea:{idea.id}"
        if db.scalar(select(Alert.id).where(Alert.dedupe_key == key)):
            continue
        alert = Alert(
            ticker=idea.ticker,
            kind="swing_idea",
            title=f"Swing {idea.side}: {idea.ticker} ({idea.regime} regime)",
            body=(f"Entry ~{idea.entry:.2f}, stop {idea.stop:.2f}, target {idea.target:.2f}, "
                  f"{idea.shares} shares risking {idea.risk_amount:,.0f}. "
                  f"{idea.plan.get('support', 0)} supporting categories."),
            dedupe_key=key,
            payload={"idea_id": idea.id},
        )
        db.add(alert)
        new.append(alert)
    db.commit()
    _push_webhook(new)


def _events(db: Session, tickers: list[str], as_of: date) -> list[dict[str, Any]]:
    horizon = as_of + timedelta(days=EVENTS_LOOKAHEAD_DAYS)
    latest: dict[str, FactFundamentals] = {}
    for f in db.scalars(select(FactFundamentals).where(FactFundamentals.ticker.in_(tickers))
                        .order_by(FactFundamentals.as_of)):
        latest[f.ticker] = f
    events = [
        {"date": f.next_earnings_date, "ticker": t, "kind": "earnings",
         "label": f"{t} earnings", "source": "yfinance calendar"}
        for t, f in latest.items()
        if f.next_earnings_date and as_of < f.next_earnings_date <= horizon
    ]
    return sorted(events, key=lambda e: e["date"])


def _recent_filings(db: Session, tickers: list[str], as_of: date) -> list[dict[str, Any]]:
    """8-Ks filed in the last 7 days by tracked tickers (catalysts just out)."""
    rows = db.scalars(
        select(FactFiling).where(FactFiling.ticker.in_(tickers), FactFiling.form.like("8-K%"),
                                 FactFiling.filing_date > as_of - timedelta(days=7),
                                 FactFiling.filing_date <= as_of)
        .order_by(FactFiling.filing_date.desc())
    ).all()
    return [{"date": f.filing_date, "ticker": f.ticker, "form": f.form, "url": f.url,
             "items": describe_items(f.items)} for f in rows]


def brief(db: Session, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or get_scoring_config()
    tickers = universe(db)
    book, ctx = load(db, cfg, tickers)
    as_of = default_as_of(book, cfg)
    result = scan(db, book, ctx, cfg, as_of, tickers)

    open_list = ideas_mod.open_ideas(db)
    open_tickers = {i.ticker for i in open_list}
    for s in result["setups"]:
        if s["status"] == "idea" and s["ticker"] in open_tickers:
            s["status"], s["reason"] = "already_open", "An idea on this ticker is still open."
    new_ideas = db.scalars(
        select(SwingIdea).where(SwingIdea.created_on == as_of)
        .options(selectinload(SwingIdea.outcome))
    ).all()
    recent_closed = db.scalars(
        select(SwingIdea).join(SwingIdeaOutcome)
        .where(SwingIdeaOutcome.status != "open",
               SwingIdeaOutcome.exit_date >= as_of - timedelta(days=7))
        .options(selectinload(SwingIdea.outcome))
        .order_by(SwingIdeaOutcome.exit_date.desc())
    ).all()
    sw = cfg["swing"]
    data = {
        "as_of": as_of,
        "regime": result["regime"],
        "sectors": result["sectors"],
        "events": _events(db, tickers, as_of),
        "recent_filings": _recent_filings(db, tickers, as_of),
        "new_ideas": [ideas_mod.idea_dict(i) for i in new_ideas],
        "open_ideas": [ideas_mod.idea_dict(i) for i in open_list],
        "recently_closed": [ideas_mod.idea_dict(i) for i in recent_closed],
        "setups": [{k: v for k, v in s.items() if k != "plan"} for s in result["setups"]],
        "review": ideas_mod.review(db, since=as_of - timedelta(days=7)),
        "rules": {
            "account_size": sw["account_size"],
            "risk_per_trade_pct": sw["risk_per_trade_pct"],
            "stop_atr_multiple": sw["stop_atr_multiple"],
            "target_r_multiple": sw["target_r_multiple"],
            "max_holding_days": sw["max_holding_days"],
            "min_net_support": sw["min_net_support"],
        },
    }
    data["markdown"] = to_markdown(data)
    return data


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1%}"


def to_markdown(b: dict[str, Any]) -> str:
    reg = b["regime"]
    lines = [f"# Swing brief — {b['as_of']}", "",
             f"## Market regime: **{reg['regime']}** (net {reg['points']:+d} over {reg['max_points']} signals)",
             f"Risk multiplier: long x{reg['policy']['long']}, short x{reg['policy']['short']}.", ""]
    for s in reg["signals"]:
        mark = {1: "+", -1: "-", 0: "=", None: "?"}[s["direction"]]
        lines.append(f"- [{mark}] {s['label']}: {s['detail']} _({s['source']}, {s['as_of']})_")
    lines += ["", "## Sectors (relative strength vs benchmark)", ""]
    for s in b["sectors"]:
        if s["rs"] is None:
            lines.append(f"- {s['sector']} ({s['etf']}): no data")
        else:
            lines.append(f"- #{s['rank']} {s['sector']} ({s['etf']}) {s['status']}: "
                         f"RS {_pct(s['rs'])} (1m {_pct(s['excess_fast'])}, 3m {_pct(s['excess_slow'])})")
    lines += ["", "## Events (next 5 sessions)", ""]
    lines += [f"- {e['date']}: {e['label']}" for e in b["events"]] or ["- None on record."]
    lines += ["", "## 8-K filed in the last 7 days", ""]
    lines += [f"- {f['date']} {f['ticker']}: " + "; ".join(i["label"] for i in f["items"])
              for f in b["recent_filings"]] or ["- None."]
    lines += ["", "## New ideas", ""]
    if not b["new_ideas"]:
        lines.append("- None today.")
    for i in b["new_ideas"]:
        lines.append(f"### {i['side'].upper()} {i['ticker']}")
        lines.append(f"Entry ~{i['entry']:.2f} · stop {i['stop']:.2f} · target {i['target']:.2f} · "
                     f"R:R {i['reward_risk']:.1f} · {i['shares']} shares · risk {i['risk_amount']:,.0f}")
        for s in i["signals"]:
            lines.append(f"- {s.get('stance') or 'missing'} · {s['category']}: {s['label']} — "
                         f"{s['detail']} _({s['source']}, {s['as_of'] or 'n/a'})_")
        for w in i["warnings"]:
            lines.append(f"- warning: {w['label']} — {w['detail']}")
        if i["missing"]:
            lines.append(f"- missing data: {', '.join(i['missing'])}")
        lines.append(f"- invalidation: {i['invalidation']}")
        lines.append("")
    lines += ["## Open ideas", ""]
    if not b["open_ideas"]:
        lines.append("- None.")
    for i in b["open_ideas"]:
        o = i["outcome"]
        lines.append(f"- {i['side']} {i['ticker']} since {i['created_on']}: {o['r_multiple']:+.2f}R "
                     f"after {o['bars_held']} sessions (stop {i['stop']:.2f}, target {i['target']:.2f})")
    lines += ["", "## Closed in the last 7 days", ""]
    if not b["recently_closed"]:
        lines.append("- None.")
    for i in b["recently_closed"]:
        o = i["outcome"]
        lines.append(f"- {i['side']} {i['ticker']}: {o['status']} on {o['exit_date']} at "
                     f"{o['exit_price']:.2f} → {o['r_multiple']:+.2f}R")
    return "\n".join(lines) + "\n"


def run_daily_safe(db: Session) -> dict[str, Any] | None:
    """Pipeline hook: a broken swing run must never fail ingestion."""
    try:
        return run_daily(db)
    except Exception:  # noqa: BLE001 - failure isolation, same as ingestion
        db.rollback()
        logger.exception("swing run failed")
        return None


def archive_brief(db: Session, cfg: dict[str, Any] | None = None) -> SwingBriefArchive:
    """Freeze today's brief (re-running the same day replaces it)."""
    from fastapi.encoders import jsonable_encoder

    b = brief(db, cfg)
    row = db.get(SwingBriefArchive, b["as_of"]) or SwingBriefArchive(as_of=b["as_of"])
    row.regime = b["regime"]["regime"]
    row.new_ideas = len(b["new_ideas"])
    row.markdown = b["markdown"]
    row.payload = jsonable_encoder({k: v for k, v in b.items() if k != "markdown"})
    row.created_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    return row
