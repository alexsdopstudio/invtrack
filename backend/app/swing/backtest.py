"""Swing backtest: replay the rules day by day over past sessions, in memory.

Same code path as the live desk (service.scan -> evaluate -> build_plan, then
ideas.grade with next-open fills and costs), strictly point-in-time through
BarBook. Nothing is written to swing_idea: results go to backtest_run.

What it can and cannot tell you (also reported in the summary):
- universe: a fixed list (UNIVERSE_FILE) is much fairer than today's watchlist
  + discovery tickers, which are partly *chosen because they did well*;
- non-price categories only exist as far back as they were ingested (Form 4
  ~180 days, filings and contracts ~1 year, fundamentals scores since you
  started scoring). Earlier years run on technical + sector + regime only —
  `coverage` shows, per year, how often each category had data."""

import logging
from collections import defaultdict
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from ..config import get_scoring_config
from ..ingestion import targets
from ..models import BacktestRun
from . import ideas as ideas_mod
from . import service

logger = logging.getLogger(__name__)

CATEGORIES = ("sector", "insider", "congress", "fundamentals", "catalyst", "contracts")


def universe(db: Session, tickers: list[str] | None = None) -> tuple[list[str], str]:
    if tickers:
        return tickers, "explicit"
    fixed = targets.universe_tickers()
    if fixed:
        return fixed, "universe_file"
    return targets.target_tickers(db), "targets"


def max_drawdown(rs: list[float]) -> float:
    peak = equity = dd = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    return round(dd, 3)


def summarize(closed: list[SimpleNamespace], skipped: int, still_open: int,
              coverage: dict[str, dict[str, list[int]]]) -> dict[str, Any]:
    closed = sorted(closed, key=lambda i: i.outcome["exit_date"])
    rs = [i.outcome["r_multiple"] for i in closed]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]

    def group(key) -> dict[str, Any]:
        out: dict[str, list[float]] = defaultdict(list)
        for i in closed:
            out[key(i)].append(i.outcome["r_multiple"])
        return {k: ideas_mod._stats(v) for k, v in sorted(out.items())}

    by_category = {}
    for cat in CATEGORIES:
        pro, other = [], []
        for i in closed:
            stance = next((s.get("stance") for s in i.signals if s["category"] == cat), None)
            (pro if stance == "pro" else other).append(i.outcome["r_multiple"])
        by_category[cat] = {"supported": ideas_mod._stats(pro),
                            "not_supported": ideas_mod._stats(other)}

    cov = {
        year: {cat: round(have / total, 3) if total else None
               for cat, (have, total) in cats.items()}
        for year, cats in sorted(coverage.items())
    }
    curve, equity = [], 0.0
    for i in closed:
        equity += i.outcome["r_multiple"]
        curve.append({"date": i.outcome["exit_date"].isoformat(), "equity_r": round(equity, 3)})
    return {
        "overall": {
            **ideas_mod._stats(rs),
            "avg_win_r": round(sum(wins) / len(wins), 3) if wins else None,
            "avg_loss_r": round(sum(losses) / len(losses), 3) if losses else None,
            "max_drawdown_r": max_drawdown(rs),
        },
        "skipped": skipped,
        "still_open": still_open,
        "by_year": group(lambda i: str(i.outcome["exit_date"].year)),
        "by_side": group(lambda i: i.side),
        "by_regime": group(lambda i: i.regime),
        "by_exit": group(lambda i: i.outcome["status"]),
        "by_category": by_category,
        "coverage": cov,
        "equity_curve": curve,
    }


def run(db: Session, start: date, end: date, tickers: list[str] | None = None,
        cfg: dict[str, Any] | None = None, persist: bool = True) -> dict[str, Any]:
    cfg = cfg or get_scoring_config()
    sw = cfg["swing"]
    names, source = universe(db, tickers)
    book, ctx = service.load(db, cfg, names)
    days = [b.date for b in book.upto(cfg["benchmark_ticker"], end) if b.date >= start]

    open_: list[SimpleNamespace] = []
    closed: list[SimpleNamespace] = []
    skipped = 0
    refused: dict[str, int] = defaultdict(int)
    coverage: dict[str, dict[str, list[int]]] = defaultdict(lambda: {c: [0, 0] for c in CATEGORIES})
    for d in days:
        for idea in list(open_):
            g = ideas_mod.grade(idea, book, d, sw["max_holding_days"], sw["ma_mid"], sw.get("costs"))
            if g["status"] == "open":
                continue
            open_.remove(idea)
            idea.outcome = g
            if g["status"] == "skipped":
                skipped += 1
            else:
                closed.append(idea)
        result = service.scan(db, book, ctx, cfg, d, names)
        busy = {i.ticker for i in open_}
        for s in result["setups"]:
            if s.get("signals") and s["status"] not in ("no_trend",):
                for sig in s["signals"]:
                    if sig["category"] in CATEGORIES:
                        c = coverage[str(d.year)][sig["category"]]
                        c[1] += 1
                        c[0] += sig["direction"] is not None
        for s in sorted((x for x in result["setups"] if x["status"] == "idea"),
                        key=lambda x: -x.get("net_support", 0)):
            if s["ticker"] in busy:
                continue
            refusal = service.portfolio_refusal(s, open_, ctx.sectors, cfg)
            if refusal:
                refused[refusal[0]] += 1
                continue
            p = s["plan"]
            open_.append(SimpleNamespace(
                ticker=s["ticker"], side=s["side"], created_on=d, regime=result["regime"]["regime"],
                entry=p["entry"], stop=p["stop"], target=p["target"], shares=p["shares"],
                risk_per_share=p["risk_per_share"], risk_amount=p["risk_amount"],
                signals=s["signals"], outcome=None))
            busy.add(s["ticker"])

    summary = summarize(closed, skipped, len(open_), coverage)
    summary["refused_by_portfolio"] = dict(refused)
    summary["notes"] = notes(source, start, end, names)
    out = {"start": start, "end": end, "universe_source": source, "universe_size": len(names),
           "sessions": len(days), "summary": summary}
    if persist:
        params = {k: sw[k] for k in ("risk_per_trade_pct", "stop_atr_multiple", "target_r_multiple",
                                     "max_holding_days", "min_net_support") if k in sw}
        params["costs"] = sw.get("costs")
        params["regime_policy"] = sw.get("regime_policy")
        row = BacktestRun(start=start, end=end, universe_source=source, universe_size=len(names),
                          params=params, summary={**summary, "sessions": len(days)})
        db.add(row)
        db.commit()
        out["id"] = row.id
    logger.info("backtest %s..%s on %d tickers (%s): %d trades", start, end, len(names), source,
                summary["overall"]["n"])
    return out


def notes(source: str, start: date, end: date, names: list[str]) -> list[str]:
    out = []
    if source == "targets":
        out.append("Universe = today's watchlist + discovery tickers: partly picked because they "
                   "did well recently (selection bias). Set UNIVERSE_FILE to a fixed list (e.g. "
                   "S&P 500) for a fairer test.")
    if (end - start).days < 365 * 2:
        out.append("Less than two years tested: one market regime can dominate the result.")
    out.append("Non-price categories exist only as far back as they were ingested; see coverage "
               "per year. Early years test the technical, sector and regime rules alone.")
    out.append("Fills at the next session's open with slippage and commissions from scoring.yaml. "
               "Past results of mechanical rules are not a forecast.")
    return out


def default_window(years: int) -> tuple[date, date]:
    end = date.today()
    return end - timedelta(days=365 * years), end
