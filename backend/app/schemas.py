from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TickerSearchResult(BaseModel):
    ticker: str
    name: str | None
    cik: str | None
    on_watchlist: bool = False


class WatchlistCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=12)
    notes: str | None = None


class WatchlistUpdate(BaseModel):
    notes: str | None = None


class WatchlistItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticker: str
    notes: str | None
    added_at: datetime


class CongressTradeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chamber: str
    member: str
    ticker: str
    transaction_date: date
    disclosure_date: date | None
    tx_type: str
    amount_low: float | None
    amount_high: float | None
    source: str
    ingested_at: datetime


class InsiderTradeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    accession_no: str
    ticker: str
    insider_name: str | None
    insider_title: str | None
    is_officer: bool | None
    is_director: bool | None
    transaction_date: date
    code: str
    shares: float | None
    price: float | None
    value: float | None
    source: str
    ingested_at: datetime


class PricePoint(BaseModel):
    date: date
    close: float | None


class FundamentalsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticker: str
    as_of: date
    revenue_growth_yoy: float | None
    gross_margin: float | None
    operating_margin: float | None
    debt_to_equity: float | None
    pe: float | None
    forward_pe: float | None
    market_cap: float | None
    next_earnings_date: date | None = None
    shares_short: float | None = None
    short_pct_float: float | None = None
    days_to_cover: float | None = None
    short_interest_date: date | None = None
    source: str
    ingested_at: datetime


class ScoreOut(BaseModel):
    ticker: str
    total: float | None
    computed_at: datetime | None
    components: dict[str, Any] | None


class DashboardRow(BaseModel):
    ticker: str
    name: str | None
    sector: str | None
    notes: str | None
    score: float | None
    score_computed_at: datetime | None
    components: dict[str, Any] | None
    last_close: float | None
    last_congress_activity: date | None
    last_insider_activity: date | None
    sparkline: list[float]
    risk_count: int = 0


class TickerDetail(BaseModel):
    ticker: str
    name: str | None
    sector: str | None
    cik: str | None
    on_watchlist: bool
    notes: str | None
    fundamentals: FundamentalsOut | None
    score: ScoreOut | None


class IdeaRow(BaseModel):
    ticker: str
    name: str | None
    sector: str | None
    score: float | None
    components: dict[str, Any] | None
    buys: int
    sells: int
    buyers: int
    last_activity: date | None
    net_dollars: float
    last_close: float | None
    sparkline: list[float]


class InsiderIdeaRow(BaseModel):
    ticker: str
    name: str | None
    sector: str | None
    score: float | None
    components: dict[str, Any] | None
    buyers: int
    buys: int
    total_value: float
    last_activity: date | None
    last_close: float | None
    sparkline: list[float]


class PriceStats(BaseModel):
    ticker: str
    cagr_1y: float  # last 365 days
    annual_vol: float  # last 365 days
    max_drawdown: float  # last 365 days
    cagr_full: float  # whole ingested history (full_years)
    max_drawdown_full: float
    full_years: float
    atr_14: float | None
    last_close: float
    data_points: int
    first_date: date
    last_date: date


class ScreenerCriterion(BaseModel):
    value: float | None
    threshold: dict[str, float]
    status: str  # pass | fail | unknown


class ScreenerRow(BaseModel):
    ticker: str
    name: str | None
    sector: str | None
    criteria: dict[str, ScreenerCriterion]
    passed: int
    failed: int
    unknown: int
    data_as_of: date | None


class AiReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    ticker: str
    accession_no: str
    model: str
    created_at: datetime
    report_md: str
    sections_meta: dict[str, Any] | None


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    ticker: str
    kind: str
    title: str
    body: str
    seen: bool


class RiskFlag(BaseModel):
    id: str
    severity: str  # warning | serious
    label: str
    detail: str


class ScoreHistoryEntry(BaseModel):
    date: date
    total: float
    contributions: dict[str, float]
    deltas: dict[str, float] | None
    total_delta: float | None


class TrackRecordHorizon(BaseModel):
    n: int
    mean_excess: float | None
    ci95: float | None = None
    hit_rate: float | None


class TrackRecordBand(BaseModel):
    band: str  # bearish | neutral | bullish
    horizons: dict[str, TrackRecordHorizon]


class TrackRecordComponent(BaseModel):
    component: str
    n: int
    horizon_days: int
    bottom_mean_excess: float | None
    top_mean_excess: float | None
    spread: float | None


class TrackRecordSummary(BaseModel):
    benchmark: str
    as_of: date
    samples: int
    raw_observations: int = 0
    insufficient_data: bool
    min_samples: int
    bands: list[TrackRecordBand]
    components: list[TrackRecordComponent]
    note: str


class PoliticianRow(BaseModel):
    chamber: str
    member: str
    trades: int
    buys: int
    sells: int
    tickers: int
    measured_buys: int
    horizon_days: int
    mean_excess: float | None
    hit_rate: float | None
    weight: float
    last_activity: date | None


class IngestionRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    rows_upserted: int
    error: str | None
    calls_ok: int | None = None
    calls_failed: int | None = None
    call_detail: dict[str, Any] | None = None


class IngestHost(BaseModel):
    host: str
    ok: int
    failed: int
    statuses: dict[str, int]
    errors: list[str]


class IngestDay(BaseModel):
    date: date
    runs: int
    ok_runs: int
    error_runs: int
    rows: int
    calls_ok: int
    calls_failed: int
    sources_failing: list[str]


class IngestCell(BaseModel):
    date: date
    source: str
    status: str  # ok | partial | mixed | error | running
    runs: int
    ok_runs: int
    error_runs: int
    rows: int
    calls_ok: int
    calls_failed: int
    tracked: bool  # False = runs recorded before call tracking existed
    last_error: str | None
    last_run_id: int | None
    hosts: list[IngestHost]


class IngestTotals(BaseModel):
    runs: int
    ok_runs: int
    error_runs: int
    calls_ok: int
    calls_failed: int
    call_success_rate: float | None


class IngestDaily(BaseModel):
    start: date
    end: date
    days_requested: int
    sources: list[str]
    totals: IngestTotals
    days: list[IngestDay]
    cells: list[IngestCell]
    hosts: list[IngestHost]


class IngestRequest(BaseModel):
    sources: list[str] | None = None


# --- swing layer -------------------------------------------------------------


class RegimeSignal(BaseModel):
    id: str
    label: str
    direction: int | None  # +1 supportive, -1 hostile, 0 neutral, None missing
    value: float | None
    detail: str
    source: str
    as_of: str | None


class RegimeOut(BaseModel):
    as_of: str | None
    benchmark: str
    regime: str  # favorable | neutral | defensive | unknown
    points: int
    max_points: int
    ratio: float
    signals: list[RegimeSignal]
    policy: dict[str, float]
    thresholds: dict[str, float]


class SectorRow(BaseModel):
    sector: str
    etf: str
    status: str  # leading | neutral | lagging | missing
    rank: int | None
    rs: float | None
    excess_fast: float | None
    excess_slow: float | None
    return_slow: float | None
    above_ma50: bool | None
    as_of: str | None


class SwingSignal(BaseModel):
    category: str  # technical | sector | insider | congress | fundamentals | catalyst | contracts
    direction: int | None
    stance: str | None = None  # pro | con | neutral | None (missing)
    label: str
    detail: str
    value: float | None = None
    source: str
    as_of: str | None


class SwingWarning(BaseModel):
    id: str
    label: str
    detail: str
    source: str


class SwingOutcomeOut(BaseModel):
    status: str  # open | target | stop | invalidated | expired | skipped
    exit_date: date | None
    exit_price: float | None
    fill_price: float | None = None
    fill_date: date | None = None
    r_multiple: float | None
    mfe_r: float | None
    mae_r: float | None
    bars_held: int
    last_price_date: date | None


class SwingIdeaOut(BaseModel):
    id: int
    created_on: date
    ticker: str
    side: str
    regime: str
    entry: float
    stop: float
    target: float
    risk_per_share: float
    shares: int
    risk_amount: float
    position_value: float
    reward_risk: float
    invalidation: str
    signals: list[SwingSignal]
    warnings: list[SwingWarning]
    missing: list[str]
    plan: dict[str, Any]
    outcome: SwingOutcomeOut | None


class SwingSetup(BaseModel):
    ticker: str
    as_of: str | None
    status: str  # idea | already_open | no_trend | weak_support | regime_blocked | ...
    side: str | None
    reason: str | None = None
    signals: list[SwingSignal] = []
    warnings: list[SwingWarning] = []
    missing: list[str] = []
    support: int | None = None
    against: int | None = None
    net_support: int | None = None


class SwingEvent(BaseModel):
    date: date
    ticker: str
    kind: str
    label: str
    source: str


class FilingItem(BaseModel):
    code: str
    label: str
    polarity: int  # -1 red flag, 0 informational
    kind: str  # serious | warning | earnings | info


class FilingOut(BaseModel):
    accession_no: str
    form: str
    filing_date: date
    report_date: date | None
    url: str | None
    items: list[FilingItem]


class RecentFiling(BaseModel):
    date: date
    ticker: str
    form: str
    url: str | None
    items: list[FilingItem]


class SwingStats(BaseModel):
    n: int
    hit_rate: float | None
    avg_r: float | None
    total_r: float | None


class SwingOverall(SwingStats):
    avg_win_r: float | None
    avg_loss_r: float | None
    worst_mae_r: float | None


class SwingCategoryStats(BaseModel):
    supported: SwingStats
    not_supported: SwingStats


class SwingReview(BaseModel):
    since: date | None
    overall: SwingOverall
    by_side: dict[str, SwingStats]
    by_regime: dict[str, SwingStats]
    by_exit: dict[str, SwingStats]
    by_category: dict[str, SwingCategoryStats]
    has_open_ideas: bool
    skipped: int = 0


class SwingBrief(BaseModel):
    as_of: date
    regime: RegimeOut
    sectors: list[SectorRow]
    events: list[SwingEvent]
    recent_filings: list[RecentFiling]
    new_ideas: list[SwingIdeaOut]
    open_ideas: list[SwingIdeaOut]
    recently_closed: list[SwingIdeaOut]
    setups: list[SwingSetup]
    review: SwingReview
    rules: dict[str, float]
    markdown: str


class SwingRunOut(BaseModel):
    as_of: date
    regime: str
    created: list[int]
    closed: list[int]


class DataIssue(BaseModel):
    id: str
    severity: str  # error | warning
    detail: str
    date: str | None


class DataHealthTicker(BaseModel):
    ticker: str
    role: str  # tracked | market
    status: str  # ok | warning | error
    last_bar: date | None
    issues: list[DataIssue]


class DataHealthMacro(BaseModel):
    series_id: str
    last_date: date
    status: str


class DataHealthSource(BaseModel):
    source: str
    status: str
    started_at: datetime
    rows_upserted: int
    error: str | None


class CrossCheck(BaseModel):
    source: str
    tickers_checked: int
    max_diff: float


class DataHealth(BaseModel):
    market_date: date | None
    cross_check: CrossCheck
    summary: dict[str, int]
    tickers: list[DataHealthTicker]
    macro: list[DataHealthMacro]
    sources: list[DataHealthSource]


class ArchivedBriefRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    as_of: date
    regime: str
    new_ideas: int
    created_at: datetime


class ArchivedBrief(ArchivedBriefRow):
    markdown: str
    payload: dict[str, Any]


class ContractOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    award_id: str
    recipient_name: str | None
    amount: float | None
    start_date: date | None
    end_date: date | None
    agency: str | None
    sub_agency: str | None
    description: str | None
    url: str | None = None


class FundPosition(BaseModel):
    cusip: str
    issuer: str
    ticker: str | None
    value: float | None
    shares: float | None
    prev_shares: float | None
    weight: float
    change: str  # new | added | reduced | held | exited


class FundOption(BaseModel):
    issuer: str
    ticker: str | None
    put_call: str
    value: float | None


class FundOut(BaseModel):
    fund_cik: str
    fund_name: str
    period: date
    prev_period: date | None
    filing_date: date
    total_value: float
    positions: list[FundPosition]
    options: list[FundOption]
    source: str


class TickerFundOut(FundPosition):
    fund_cik: str
    fund_name: str
    period: date
    filing_date: date


class BacktestRunRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    start: date
    end: date
    universe_source: str
    universe_size: int


class BacktestRunOut(BacktestRunRow):
    params: dict[str, Any]
    summary: dict[str, Any]
