"""Idea lifecycle: create ideas from setups, then grade them automatically.

Outcome rules, evaluated bar by bar after the idea's date (conservative):
- the plan is published after the close, so the fill is the NEXT session's
  open (plus slippage) — never the close the plan was computed on. If that
  open is already through the stop or the target, the plan was void before
  it could be entered: status "skipped", excluded from the stats;
- R is measured against the risk actually taken (fill to stop), net of
  slippage on both sides and commissions (swing.costs in scoring.yaml);
- a gap through the stop exits at the open (gap risk is real, not hidden);
- stop and target touched the same day counts as the stop;
- a daily close through the 50-day average exits at that close (invalidated);
- after max_holding_days sessions the idea expires at the close.
R multiple = (exit - fill) / (fill - stop) per share, signed by side."""

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import SwingIdea, SwingIdeaOutcome
from .bars import BarBook, sma


def open_ideas(db: Session) -> list[SwingIdea]:
    return list(db.scalars(
        select(SwingIdea)
        .join(SwingIdeaOutcome)
        .where(SwingIdeaOutcome.status == "open")
        .options(selectinload(SwingIdea.outcome))
        .order_by(SwingIdea.created_on)
    ))


def create_idea(db: Session, setup: dict[str, Any], regime: dict[str, Any], as_of: date) -> SwingIdea:
    plan = setup["plan"]
    idea = SwingIdea(
        created_on=as_of,
        ticker=setup["ticker"],
        side=setup["side"],
        regime=regime["regime"],
        entry=plan["entry"],
        stop=plan["stop"],
        target=plan["target"],
        risk_per_share=plan["risk_per_share"],
        shares=plan["shares"],
        risk_amount=plan["risk_amount"],
        position_value=plan["position_value"],
        reward_risk=plan["reward_risk"],
        invalidation=plan["invalidation"],
        signals=setup["signals"],
        warnings=setup.get("warnings", []),
        missing=setup.get("missing", []),
        plan={
            "inputs": plan["inputs"],
            "sizing": plan["sizing"],
            "entry_note": plan["entry_note"],
            "support": setup["support"],
            "against": setup["against"],
            "net_support": setup["net_support"],
            "regime_points": regime["points"],
            "regime_signals": [
                {k: s[k] for k in ("id", "direction", "value")} for s in regime["signals"]
            ],
        },
    )
    idea.outcome = SwingIdeaOutcome(status="open", r_multiple=0.0, mfe_r=0.0, mae_r=0.0,
                                    bars_held=0, last_price_date=as_of)
    db.add(idea)
    return idea


REF_CLOSE_TOLERANCE = 1e-4


def adjustment_factor(idea: Any, book: BarBook) -> float:
    """How much the provider has re-scaled this ticker's history since the
    idea was created: today's adjusted close of the plan's bar (last bar up to the creation
    day) divided by
    the close the plan was computed on (1.0 when unchanged or unknown).
    A 2:1 split later gives 0.5; a 1% dividend gives ~0.99."""
    plan = getattr(idea, "plan", None) or {}
    # The unrounded close the plan was computed on (live ideas store it in
    # plan.inputs). Without it (backtest ideas, which grade on the same
    # series they were built from) there is nothing to correct.
    ref = (plan.get("inputs") or {}).get("close")
    bars = book.upto(idea.ticker, idea.created_on)
    # the plan was computed on the last bar up to created_on
    if not ref or not bars or bars[-1].close <= 0:
        return 1.0
    factor = bars[-1].close / ref
    return 1.0 if abs(factor - 1.0) < REF_CLOSE_TOLERANCE else factor


def grade(idea: SwingIdea, book: BarBook, as_of: date, max_holding: int, ma_mid: int,
          costs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recompute the outcome from scratch on all bars up to as_of
    (idempotent: re-grading never drifts). Bars are split/dividend-adjusted
    and the provider rewrites history after each event, while the plan's
    levels were frozen in the old scale: they are rescaled by
    adjustment_factor() first, so prices in the result (fill, exit) are in
    today's adjusted scale and R multiples are unaffected by the rewrite."""
    costs = costs or {}
    slip = float(costs.get("slippage_pct", 0.0))
    commission = float(costs.get("commission_per_trade", 0.0))
    sign = 1 if idea.side == "long" else -1
    later = book.after(idea.ticker, idea.created_on, as_of)
    factor = adjustment_factor(idea, book)
    stop, target = idea.stop * factor, idea.target * factor
    base = {"status": "open", "exit_date": None, "exit_price": None, "fill_price": None,
            "fill_date": None, "r_multiple": 0.0, "mfe_r": 0.0, "mae_r": 0.0, "bars_held": 0,
            "last_price_date": idea.created_on}
    if not later:
        return base

    first = later[0]
    through_stop = first.open <= stop if sign == 1 else first.open >= stop
    through_target = first.open >= target if sign == 1 else first.open <= target
    if through_stop or through_target:
        return {**base, "status": "skipped", "fill_date": first.date, "exit_date": first.date,
                "exit_price": first.open, "last_price_date": first.date}

    fill = first.open * (1 + sign * slip)  # pay up to get in
    risk = abs(fill - stop)
    if risk <= 0:
        return {**base, "status": "skipped", "fill_date": first.date, "exit_date": first.date,
                "exit_price": first.open, "last_price_date": first.date}
    # per-share commission in today's price scale (a split multiplies shares)
    commission_ps = (2 * commission / idea.shares) * factor if idea.shares else 0.0

    def move(price: float) -> float:  # gross excursion in R
        return sign * (price - fill) / risk

    def realized(price: float) -> float:  # net R if we exited here
        exit_net = price * (1 - sign * slip)
        return (sign * (exit_net - fill) - commission_ps) / risk

    history = book.upto(idea.ticker, idea.created_on)
    mfe = mae = 0.0
    result: dict[str, Any] = {"status": "open", "exit_date": None, "exit_price": None}
    last_close = fill
    held = 0
    for bar in later:
        held += 1
        history = [*history, bar]
        favorable = bar.high if sign == 1 else bar.low
        adverse = bar.low if sign == 1 else bar.high
        # on the fill bar the open is the entry itself, already checked above
        stop_hit_open = held > 1 and ((bar.open <= stop) if sign == 1 else (bar.open >= stop))
        stop_hit = (adverse <= stop) if sign == 1 else (adverse >= stop)
        target_open = held > 1 and ((bar.open >= target) if sign == 1 else (bar.open <= target))
        target_hit = (favorable >= target) if sign == 1 else (favorable <= target)

        if stop_hit_open:
            exit_status, exit_price = "stop", bar.open
        elif stop_hit:
            exit_status, exit_price = "stop", stop
        elif target_open:
            exit_status, exit_price = "target", bar.open
        elif target_hit:
            exit_status, exit_price = "target", target
        else:
            exit_status = exit_price = None

        if exit_status == "stop":
            # intraday order unknown: only the open is known to precede the stop
            mfe = max(mfe, move(bar.open))
            mae = min(mae, move(exit_price))
        elif exit_status == "target":
            mfe = max(mfe, move(exit_price))
            mae = min(mae, move(adverse))
        else:
            mfe = max(mfe, move(favorable))
            mae = min(mae, move(adverse))
        if exit_status:
            result = {"status": exit_status, "exit_date": bar.date, "exit_price": exit_price}
            last_close = exit_price
            break

        last_close = bar.close
        ma = sma(history, ma_mid)
        if ma is not None and ((sign == 1 and bar.close < ma) or (sign == -1 and bar.close > ma)):
            result = {"status": "invalidated", "exit_date": bar.date, "exit_price": bar.close}
            break
        if held >= max_holding:
            result = {"status": "expired", "exit_date": bar.date, "exit_price": bar.close}
            break

    return {
        **result,
        "fill_price": round(fill, 4),
        "fill_date": first.date,
        "r_multiple": round(realized(last_close), 3),
        "mfe_r": round(mfe, 3),
        "mae_r": round(mae, 3),
        "bars_held": held,
        "last_price_date": later[held - 1].date,
    }


def update_outcomes(db: Session, book: BarBook, cfg: dict[str, Any], as_of: date) -> list[SwingIdea]:
    """Re-grade every open idea; returns those that closed on this pass."""
    sw = cfg["swing"]
    closed = []
    for idea in open_ideas(db):
        g = grade(idea, book, as_of, sw["max_holding_days"], sw["ma_mid"], sw.get("costs"))
        o = idea.outcome
        for k, v in g.items():
            setattr(o, k, v)
        o.updated_at = datetime.now(timezone.utc)
        if g["status"] != "open":
            closed.append(idea)
    return closed


def idea_dict(idea: SwingIdea) -> dict[str, Any]:
    o = idea.outcome
    return {
        "id": idea.id,
        "created_on": idea.created_on,
        "ticker": idea.ticker,
        "side": idea.side,
        "regime": idea.regime,
        "entry": idea.entry,
        "stop": idea.stop,
        "target": idea.target,
        "risk_per_share": idea.risk_per_share,
        "shares": idea.shares,
        "risk_amount": idea.risk_amount,
        "position_value": idea.position_value,
        "reward_risk": idea.reward_risk,
        "invalidation": idea.invalidation,
        "signals": idea.signals,
        "warnings": idea.warnings,
        "missing": idea.missing,
        "plan": idea.plan,
        "outcome": {
            "status": o.status,
            "exit_date": o.exit_date,
            "exit_price": o.exit_price,
            "fill_price": o.fill_price,
            "fill_date": o.fill_date,
            "r_multiple": o.r_multiple,
            "mfe_r": o.mfe_r,
            "mae_r": o.mae_r,
            "bars_held": o.bars_held,
            "last_price_date": o.last_price_date,
        } if o else None,
    }


def _stats(rs: list[float]) -> dict[str, Any]:
    if not rs:
        return {"n": 0, "hit_rate": None, "avg_r": None, "total_r": None}
    return {
        "n": len(rs),
        "hit_rate": round(sum(1 for x in rs if x > 0) / len(rs), 4),
        "avg_r": round(sum(rs) / len(rs), 3),
        "total_r": round(sum(rs), 3),
    }


def review(db: Session, since: date | None = None) -> dict[str, Any]:
    """Weekly-review metrics on closed ideas: results in R multiples, by
    side, regime, exit reason and by which signal categories supported the
    trade. Metrics only — no narrative."""
    stmt = (
        select(SwingIdea)
        .join(SwingIdeaOutcome)
        .where(SwingIdeaOutcome.status != "open")
        .options(selectinload(SwingIdea.outcome))
    )
    if since is not None:
        stmt = stmt.where(SwingIdeaOutcome.exit_date >= since)
    graded = list(db.scalars(stmt))
    skipped = sum(1 for i in graded if i.outcome.status == "skipped")
    closed = [i for i in graded if i.outcome.status != "skipped"]
    rs = [i.outcome.r_multiple for i in closed if i.outcome.r_multiple is not None]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]

    def group(key) -> dict[str, Any]:
        out: dict[str, list[float]] = {}
        for i in closed:
            out.setdefault(key(i), []).append(i.outcome.r_multiple or 0.0)
        return {k: _stats(v) for k, v in sorted(out.items())}

    by_category = {}
    for cat in ("sector", "insider", "congress", "fundamentals", "catalyst", "contracts"):
        pro, other = [], []
        for i in closed:
            stance = next((s.get("stance") for s in i.signals if s["category"] == cat), None)
            (pro if stance == "pro" else other).append(i.outcome.r_multiple or 0.0)
        by_category[cat] = {"supported": _stats(pro), "not_supported": _stats(other)}

    still_open = db.scalar(
        select(SwingIdeaOutcome.id).where(SwingIdeaOutcome.status == "open").limit(1)
    ) is not None
    return {
        "since": since,
        "overall": {
            **_stats(rs),
            "avg_win_r": round(sum(wins) / len(wins), 3) if wins else None,
            "avg_loss_r": round(sum(losses) / len(losses), 3) if losses else None,
            "worst_mae_r": round(min((i.outcome.mae_r or 0.0) for i in closed), 3) if closed else None,
        },
        "by_side": group(lambda i: i.side),
        "by_regime": group(lambda i: i.regime),
        "by_exit": group(lambda i: i.outcome.status),
        "by_category": by_category,
        "has_open_ideas": still_open,
        "skipped": skipped,
    }
