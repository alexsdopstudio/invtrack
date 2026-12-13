"""Point-in-time daily bars for the swing layer.

Everything in app.swing reads prices through a BarBook: all bars for the
needed tickers are loaded once, and every computation asks for the bars *up
to* a given date. That makes the same code serve today's brief and a replay
of past days without ever peeking at the future."""

import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import FactPrice

TRADING_DAYS_PER_YEAR = 252


@dataclass(frozen=True)
class Bar:
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: float


class BarBook:
    def __init__(self, bars: dict[str, list[Bar]]):
        self._bars = bars
        self._dates = {t: [b.date for b in bs] for t, bs in bars.items()}
        self.macro: dict[str, list[tuple[date, float]]] = {}  # FRED series, set by the loader

    @classmethod
    def load(cls, db: Session, tickers: list[str]) -> "BarBook":
        rows = db.execute(
            select(FactPrice)
            .where(FactPrice.ticker.in_(set(tickers)), FactPrice.close.is_not(None))
            .order_by(FactPrice.ticker, FactPrice.date)
        ).scalars()
        bars: dict[str, list[Bar]] = {}
        for r in rows:
            close = r.close
            bars.setdefault(r.ticker, []).append(
                Bar(
                    date=r.date,
                    open=r.open if r.open is not None else close,
                    high=r.high if r.high is not None else close,
                    low=r.low if r.low is not None else close,
                    close=close,
                    volume=r.volume or 0.0,
                )
            )
        return cls(bars)

    def upto(self, ticker: str, as_of: date) -> list[Bar]:
        """Bars dated on or before as_of (ascending)."""
        bars = self._bars.get(ticker, [])
        return bars[: bisect_right(self._dates.get(ticker, []), as_of)]

    def after(self, ticker: str, start: date, end: date) -> list[Bar]:
        """Bars strictly after start, up to and including end."""
        dates = self._dates.get(ticker, [])
        bars = self._bars.get(ticker, [])
        return bars[bisect_right(dates, start) : bisect_right(dates, end)]

    def last_date(self, ticker: str) -> date | None:
        dates = self._dates.get(ticker)
        return dates[-1] if dates else None


def sma(bars: list[Bar], n: int) -> float | None:
    if len(bars) < n or n <= 0:
        return None
    return sum(b.close for b in bars[-n:]) / n


def atr(bars: list[Bar], n: int) -> float | None:
    """Average true range over the last n bars (simple average)."""
    if len(bars) < n + 1:
        return None
    trs = [
        max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close))
        for prev, cur in zip(bars[-n - 1 : -1], bars[-n:])
    ]
    return sum(trs) / n


def window_return(bars: list[Bar], n: int) -> float | None:
    """Close-to-close return over the last n bars."""
    if len(bars) < n + 1 or bars[-n - 1].close <= 0:
        return None
    return bars[-1].close / bars[-n - 1].close - 1.0


def realized_vol(bars: list[Bar], n: int) -> float | None:
    """Annualized standard deviation of daily log returns over n bars."""
    if len(bars) < n + 1:
        return None
    window = bars[-n - 1 :]
    rets = [
        math.log(b.close / a.close)
        for a, b in zip(window, window[1:])
        if a.close > 0 and b.close > 0
    ]
    if len(rets) < 2:
        return None
    mean = sum(rets) / len(rets)
    var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(TRADING_DAYS_PER_YEAR)


def avg_dollar_volume(bars: list[Bar], n: int) -> float | None:
    if len(bars) < n:
        return None
    return sum(b.close * b.volume for b in bars[-n:]) / n
