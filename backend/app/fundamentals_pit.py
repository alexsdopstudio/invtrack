"""Point-in-time fundamentals rebuilt from SEC XBRL (fact_xbrl).

`PitCompany.metrics(d)` answers "what did the filings published strictly
before d say?" — never a value filed on or after d, and for each period the
latest version (restatement) filed before d.

Flows (income, cash flow) become trailing-twelve-month sums of discrete
quarters. 10-Qs report income statements per quarter but cash flows only
year-to-date, and 10-Ks only the full year, so quarters are also derived by
differencing periods that share a fiscal-year start (6M - 3M = Q2, FY - 9M =
Q4). A TTM needs 4 contiguous quarters (span 350-380 days) whose last one
ended within `MAX_STALE_DAYS`; otherwise it is None (missing, never zero).
Annual-only filers (20-F/40-F) fall back to the latest fiscal year.

Market cap = as-reported shares (dei cover page) put on today's split basis
x the split-only close on d. fact_price holds split+dividend-adjusted
closes, so the split-only close is rebuilt from the dividend history
(close_prev = adj_prev / F + div, F *= 1 - div / close_prev, walking back
from the latest ex-date). Without this, a dividend payer's past P/E would
look ~yield x years cheaper than it was.

The metric set mirrors the live fundamentals component (revenue growth,
operating margin, D/E, P/E with the same loss-maker / negative-equity
rules), so `score()` reproduces the live sub-score as of any past date.
Extra metrics (earnings/FCF yield, gross profitability, book/market) are
classic research factors offered for validation only.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import FactCorporateAction, FactXbrl
from .scoring.fundamentals import BAND_SCORES, band_metric

MAX_STALE_DAYS = 200       # latest quarter must have ended within this many days
ANNUAL_STALE_DAYS = 470    # annual-only filers: ~15 months
QUARTER_DAYS = (80, 100)
YEAR_DAYS = (350, 380)

REVENUE = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
           "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense"]
OCF = ["NetCashProvidedByUsedInOperatingActivities"]
CAPEX = ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"]
COST = ["CostOfRevenue", "CostOfGoodsAndServicesSold"]
EQUITY = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
SHARES = "EntityCommonStockSharesOutstanding"


@dataclass
class Fact:
    start: date | None
    end: date
    days: int
    value: float
    filed: date


@dataclass
class Period:
    start: date
    end: date
    value: float

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def visible(facts: list[Fact], d: date) -> dict[tuple, Fact]:
    """Latest version of each period filed strictly before d."""
    out: dict[tuple, Fact] = {}
    for f in facts:  # sorted by filed ascending
        if f.filed >= d:
            break
        out[(f.start, f.end)] = f
    return out


def quarters(facts: dict[tuple, Fact]) -> list[Period]:
    """Discrete quarters: reported 3-month periods plus differences of
    year-to-date periods that share a start date. Keyed by end date; an
    explicitly reported quarter wins over a derived one."""
    durations = [f for f in facts.values() if f.start is not None]
    by_start: dict[date, list[Fact]] = {}
    for f in durations:
        by_start.setdefault(f.start, []).append(f)
    derived: dict[date, Period] = {}
    explicit: dict[date, Period] = {}
    for start, group in by_start.items():
        group.sort(key=lambda f: f.end)
        prev: Fact | None = None
        for f in group:
            if prev is None:
                p = Period(start, f.end, f.value)
            else:
                p = Period(prev.end + timedelta(days=1), f.end, f.value - prev.value)
            if QUARTER_DAYS[0] <= p.days <= QUARTER_DAYS[1]:
                (explicit if prev is None else derived)[p.end] = p
            prev = f
    merged = {**derived, **explicit}
    return [merged[k] for k in sorted(merged)]


def _ttm_from(qs: list[Period], last: int) -> float | None:
    if last < 3:
        return None
    window = qs[last - 3:last + 1]
    span = (window[-1].end - window[0].start).days + 1
    if not YEAR_DAYS[0] <= span <= YEAR_DAYS[1]:
        return None
    return sum(p.value for p in window)


def ttm(facts: dict[tuple, Fact], d: date, lag_years: int = 0) -> tuple[float, date] | None:
    """Trailing-twelve-month sum as known before d; lag_years=1 gives the
    TTM ending ~one year before the latest one (for YoY growth)."""
    qs = quarters(facts)
    if qs and (d - qs[-1].end).days <= MAX_STALE_DAYS:
        last = len(qs) - 1
        if lag_years:
            target = qs[-1].end - timedelta(days=365 * lag_years)
            ends = [q.end for q in qs]
            i = bisect.bisect_left(ends, target - timedelta(days=20))
            if i >= len(qs) or abs((qs[i].end - target).days) > 20:
                return None
            last = i
        value = _ttm_from(qs, last)
        if value is not None:
            return value, qs[last].end
    # annual-only fallback (20-F / 40-F filers, or no usable quarters)
    years = sorted((f for f in facts.values()
                    if f.start is not None and YEAR_DAYS[0] <= f.days <= YEAR_DAYS[1]), key=lambda f: f.end)
    if not years or (d - years[-1].end).days > ANNUAL_STALE_DAYS:
        return None
    if not lag_years:
        return years[-1].value, years[-1].end
    target = years[-1].end - timedelta(days=365 * lag_years)
    for f in reversed(years[:-1]):
        if abs((f.end - target).days) <= 20:
            return f.value, f.end
    return None


def _merge_ttm(series: dict[str, list[Fact]], tags: list[str], d: date, lag_years: int = 0):
    """TTM over alternative tags for one concept. Companies switch tags over
    time (e.g. 10-K under `Revenues`, 10-Qs under the ASC 606 tag), so the
    visible facts are merged per period first — priority tag wins when two
    tags cover the same period — and quarters are derived from the merged
    series. Returns (value, period end)."""
    merged: dict[tuple, Fact] = {}
    for tag in reversed(tags):
        if tag in series:
            merged.update(visible(series[tag], d))
    return ttm(merged, d, lag_years) if merged else None


def _latest_instant(series: dict[str, list[Fact]], tags: list[str], d: date) -> tuple[float, date] | None:
    best = None
    for tag in tags:
        vis = [f for f in visible(series.get(tag, []), d).values() if f.start is None]
        if vis:
            f = max(vis, key=lambda f: f.end)
            if best is None or f.end > best[1]:
                best = (f.value, f.end)
    return best


@dataclass
class PitCompany:
    ticker: str
    series: dict[str, list[Fact]]
    closes: list[tuple[date, float]] = field(default_factory=list)  # adjusted, ascending
    dividends: list[tuple[date, float]] = field(default_factory=list)
    splits: list[tuple[date, float]] = field(default_factory=list)
    _split_close: dict[date, float] | None = None
    _dates: list[date] = field(default_factory=list)

    @classmethod
    def load(cls, db: Session, ticker: str, closes: list[tuple[date, float]] | None = None) -> "PitCompany":
        series: dict[str, list[Fact]] = {}
        for r in db.scalars(select(FactXbrl).where(FactXbrl.ticker == ticker)
                            .order_by(FactXbrl.filed, FactXbrl.id)):
            series.setdefault(r.tag, []).append(Fact(r.period_start, r.period_end, r.days, r.value, r.filed))
        acts = db.scalars(select(FactCorporateAction).where(FactCorporateAction.ticker == ticker)
                          .order_by(FactCorporateAction.date)).all()
        if closes is None:
            from .models import FactPrice
            closes = [(p.date, p.close) for p in db.scalars(
                select(FactPrice).where(FactPrice.ticker == ticker).order_by(FactPrice.date))]
        return cls(ticker, series, closes,
                   [(a.date, a.value) for a in acts if a.kind == "dividend"],
                   [(a.date, a.value) for a in acts if a.kind == "split"])

    @property
    def has_facts(self) -> bool:
        return bool(self.series)

    # --- prices -------------------------------------------------------
    def split_only_close(self, d: date) -> float | None:
        """Close on the last session <= d, adjusted for splits but not for
        dividends (i.e. what the stock traded at, on today's share basis)."""
        if self._split_close is None:
            self._split_close = self._rebuild_split_closes()
            self._dates = [c[0] for c in self.closes]
        i = bisect.bisect_right(self._dates, d) - 1
        if i < 0:
            return None
        return self._split_close.get(self.closes[i][0])

    def _rebuild_split_closes(self) -> dict[date, float]:
        if not self.closes:
            return {}
        dates = [c[0] for c in self.closes]
        factor_before: list[tuple[date, float]] = []  # (ex_date, F applying to dates < ex_date)
        F = 1.0
        for ex, div in sorted(self.dividends, reverse=True):
            i = bisect.bisect_left(dates, ex) - 1  # last session before the ex-date
            if i < 0 or ex > dates[-1]:
                continue
            close_prev = self.closes[i][1] / F + div
            if close_prev > div > 0:
                F *= 1.0 - div / close_prev
            factor_before.append((ex, F))
        out: dict[date, float] = {}
        k = 0  # factor_before is descending by ex-date
        for d, adj in reversed(self.closes):
            while k < len(factor_before) and factor_before[k][0] > d:
                k += 1
            f = factor_before[k - 1][1] if k else 1.0
            out[d] = adj / f
        return out

    def split_factor_after(self, day: date) -> float:
        f = 1.0
        for sd, ratio in self.splits:
            if sd > day and ratio > 0:
                f *= ratio
        return f

    def shares(self, d: date) -> tuple[float, date] | None:
        """Cover-page shares outstanding from the latest filing before d, on
        today's split basis. Multi-class issuers report one value per class
        for the same date; they are summed."""
        facts = [f for f in self.series.get(SHARES, []) if f.filed < d]
        if not facts:
            # no cover-page count (e.g. Alphabet): balance-sheet shares outstanding
            facts = [f for f in self.series.get("CommonStockSharesOutstanding", [])
                     if f.filed < d and f.start is None]
        if not facts:
            # multi-class issuers (per-class cover counts are dimensional and
            # absent from companyfacts): latest quarter's diluted weighted shares
            facts = [f for f in self.series.get("WeightedAverageNumberOfDilutedSharesOutstanding", [])
                     if f.filed < d and f.start is not None and QUARTER_DAYS[0] <= f.days <= QUARTER_DAYS[1]]
            if facts:
                f = max(facts, key=lambda f: (f.end, f.filed))
                return f.value * self.split_factor_after(f.end), f.end
        if not facts:
            return None
        last_filed = max(f.filed for f in facts)
        latest = [f for f in facts if f.filed == last_filed]
        end = max(f.end for f in latest)
        total = sum(f.value for f in latest if f.end == end)
        return total * self.split_factor_after(end), end

    def market_cap(self, d: date) -> float | None:
        sh, px = self.shares(d), self.split_only_close(d)
        if sh is None or px is None or sh[0] <= 0:
            return None
        return sh[0] * px

    # --- metrics ------------------------------------------------------
    def metrics(self, d: date) -> dict[str, Any]:
        s = self.series
        rev = _merge_ttm(s, REVENUE, d)
        rev_prev = _merge_ttm(s, REVENUE, d, lag_years=1)
        op = _merge_ttm(s, ["OperatingIncomeLoss"], d)
        ni = _merge_ttm(s, ["NetIncomeLoss"], d)
        gp = _merge_ttm(s, ["GrossProfit"], d)
        if gp is None and rev is not None:
            cost = _merge_ttm(s, COST, d)
            if cost is not None:
                gp = (rev[0] - cost[0], rev[1])
        ocf = _merge_ttm(s, OCF, d)
        capex = _merge_ttm(s, CAPEX, d)
        equity = _latest_instant(s, EQUITY, d)
        assets = _latest_instant(s, ["Assets"], d)
        debt = self._debt(d, equity[1] if equity else None)
        mcap = self.market_cap(d)

        out: dict[str, Any] = {"as_of": d, "market_cap": mcap}
        out["revenue_growth_yoy"] = (rev[0] / rev_prev[0] - 1.0
                                     if rev and rev_prev and rev_prev[0] > 0 else None)
        out["operating_margin"] = op[0] / rev[0] if op and rev and rev[0] > 0 else None
        out["debt_to_equity"] = (debt / equity[0] if debt is not None and equity and equity[0] != 0 else None)
        out["negative_equity"] = bool(equity and equity[0] < 0)
        out["net_income_ttm"] = ni[0] if ni else None
        out["pe"] = mcap / ni[0] if mcap and ni and ni[0] > 0 else None
        out["loss_making"] = bool(ni and ni[0] < 0) or (ni is None and op is not None and op[0] < 0)
        out["earnings_yield"] = ni[0] / mcap if mcap and ni else None
        out["fcf_yield"] = ((ocf[0] - capex[0]) / mcap if mcap and ocf and capex else None)
        out["gross_profitability"] = gp[0] / assets[0] if gp and assets and assets[0] > 0 else None
        out["book_to_market"] = equity[0] / mcap if mcap and equity else None
        out["latest_period_end"] = rev[1] if rev else None
        return out

    def _debt(self, d: date, at: date | None) -> float | None:
        """Total debt on the equity's balance-sheet date: long-term debt incl.
        current maturities (LongTermDebt, or the with-leases total, else
        noncurrent + current), plus short-term borrowings and commercial
        paper. No debt tag at all on that date = unknown (None), not zero."""
        if at is None:
            return None

        def at_date(tag: str) -> float | None:
            for f in visible(self.series.get(tag, []), d).values():
                if f.start is None and f.end == at:
                    return f.value
            return None

        def first(*tags: str) -> float | None:
            for t in tags:
                v = at_date(t)
                if v is not None:
                    return v
            return None

        lt = first("LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities")
        if lt is None:
            parts = [first("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"),
                     first("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")]
            lt = sum(p for p in parts if p is not None) if any(p is not None for p in parts) else None
        short = [first("ShortTermBorrowings", "OtherShortTermBorrowings"), at_date("CommercialPaper")]
        if lt is None and all(p is None for p in short):
            return None
        return (lt or 0.0) + sum(p for p in short if p is not None)


def score(m: dict[str, Any], cfg: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The live fundamentals sub-score rules applied to point-in-time metrics
    (same bands, same loss-maker / negative-equity verdicts, same trend
    bonus vs `previous` = the metrics as known `trend.min_days_apart` earlier)."""
    fcfg = cfg["fundamentals"]
    trend_cfg = fcfg.get("trend") or {}
    scores, detail = [], {}
    for metric, higher in (("revenue_growth_yoy", True), ("operating_margin", True),
                           ("debt_to_equity", False), ("pe", False)):
        value = m.get(metric)
        if metric == "pe" and value is None and m.get("loss_making"):
            band = "poor"
        elif metric == "debt_to_equity" and m.get("negative_equity"):
            band = "poor"
        elif value is None or metric not in fcfg:
            continue
        elif not higher and value < 0:
            band = "poor"
        else:
            band = band_metric(float(value), fcfg[metric], higher)
        sc = BAND_SCORES[band]
        if (previous and value is not None and metric in trend_cfg.get("metrics", [])
                and previous.get(metric) is not None):
            delta = float(value) - float(previous[metric])
            if abs(delta) >= trend_cfg["min_delta"]:
                direction = (1.0 if delta > 0 else -1.0) * (1.0 if higher else -1.0)
                sc = max(0.0, min(100.0, sc + direction * trend_cfg["bonus"]))
        scores.append(sc)
        detail[metric] = {"value": value, "band": band, "score": sc}
    if not scores:
        return None
    return {"score": sum(scores) / len(scores), "metrics": detail}
