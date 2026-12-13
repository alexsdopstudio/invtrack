"""Idea lifecycle: create ideas from setups, then grade them automatically.

Outcome rules, evaluated bar by bar after the idea's date (conservative):
- a gap through the stop exits at the open (gap risk is real, not hidden);
- stop and target touched the same day counts as the stop;
- a daily close through the 50-day average exits at that close (invalidated);
- after max_holding_days sessions the idea expires at the close.
R multiple = (exit - entry) / initial risk per share, signed by side."""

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


def grade(idea: SwingIdea, book: BarBook, as_of: date, max_holding: int, ma_mid: int) -> dict[str, Any]:
    """Recompute the outcome from scratch on all bars up to as_of
    (idempotent: re-grading never drifts)."""
    sign = 1 if idea.side == "long" else -1
    risk = idea.risk_per_share
    r = lambda price: sign * (price - idea.entry) / risk  # noqa: E731
    later = book.after(idea.ticker, idea.created_on, as_of)
    history = book.upto(idea.ticker, idea.created_on)

    mfe = mae = 0.0
    result: dict[str, Any] = {"status": "open", "exit_date": None, "exit_price": None}
    last_close = idea.entry
    held = 0
    for bar in later:
        held += 1
        history = [*history, bar]
        favorable = bar.high if sign == 1 else bar.low
        adverse = bar.low if sign == 1 else bar.high
        stop_hit_open = (bar.open <= idea.stop) if sign == 1 else (bar.open >= idea.stop)
        stop_hit = (adverse <= idea.stop) if sign == 1 else (adverse >= idea.stop)
        target_open = (bar.open >= idea.target) if sign == 1 else (bar.open <= idea.target)
        target_hit = (favorable >= idea.target) if sign == 1 else (favorable <= idea.target)

        if stop_hit_open:
            exit_status, exit_price = "stop", bar.open
        elif stop_hit:
            exit_status, exit_price = "stop", idea.stop
        elif target_open:
            exit_status, exit_price = "target", bar.open
        elif target_hit:
            exit_status, exit_price = "target", idea.target
        else:
            exit_status = exit_price = None

        if exit_status == "stop":
            # intraday order unknown: only the open is known to precede the stop
            mfe = max(mfe, r(bar.open))
            mae = min(mae, r(exit_price))
        elif exit_status == "target":
            mfe = max(mfe, r(exit_price))
            mae = min(mae, r(adverse))
        else:
            mfe = max(mfe, r(favorable))
            mae = min(mae, r(adverse))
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
        "r_multiple": round(r(last_close), 3),
        "mfe_r": round(mfe, 3),
        "mae_r": round(mae, 3),
        "bars_held": held,
        "last_price_date": later[held - 1].date if held else idea.created_on,
    }


def update_outcomes(db: Session, book: BarBook, cfg: dict[str, Any], as_of: date) -> list[SwingIdea]:
    """Re-grade every open idea; returns those that closed on this pass."""
    sw = cfg["swing"]
    closed = []
    for idea in open_ideas(db):
        g = grade(idea, book, as_of, sw["max_holding_days"], sw["ma_mid"])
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
    closed = list(db.scalars(stmt))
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
    }
