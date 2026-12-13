from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# JSONB on Postgres/Supabase, plain JSON elsewhere (SQLite dev/tests).
JsonCol = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DimTicker(Base):
    __tablename__ = "dim_ticker"

    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255))
    cik: Mapped[str | None] = mapped_column(String(10), index=True)
    exchange: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    watchlist_item: Mapped["WatchlistItem | None"] = relationship(back_populates="ticker_ref")


class WatchlistItem(Base):
    __tablename__ = "watchlist_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(ForeignKey("dim_ticker.ticker"), unique=True)
    notes: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    ticker_ref: Mapped[DimTicker] = relationship(back_populates="watchlist_item")


class FactCongressTrade(Base):
    __tablename__ = "fact_congress_trade"
    __table_args__ = (
        UniqueConstraint(
            "chamber", "member", "ticker", "transaction_date", "tx_type", "amount_low",
            name="uq_congress_trade_natural",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chamber: Mapped[str] = mapped_column(String(8))  # senate | house
    member: Mapped[str] = mapped_column(String(128))
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    transaction_date: Mapped[date] = mapped_column(Date)
    disclosure_date: Mapped[date | None] = mapped_column(Date)
    tx_type: Mapped[str] = mapped_column(String(16))  # buy | sell | exchange
    amount_low: Mapped[float | None] = mapped_column(Float)
    amount_high: Mapped[float | None] = mapped_column(Float)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    source: Mapped[str] = mapped_column(String(32), default="stock_watcher")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactInsiderTrade(Base):
    __tablename__ = "fact_insider_trade"
    __table_args__ = (
        UniqueConstraint("accession_no", "row_index", name="uq_insider_trade_accession_row"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    accession_no: Mapped[str] = mapped_column(String(32))
    row_index: Mapped[int] = mapped_column(Integer, default=0)
    cik: Mapped[str | None] = mapped_column(String(10), index=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    insider_name: Mapped[str | None] = mapped_column(String(128))
    insider_title: Mapped[str | None] = mapped_column(String(128))
    is_officer: Mapped[bool | None] = mapped_column(default=None)
    is_director: Mapped[bool | None] = mapped_column(default=None)
    transaction_date: Mapped[date] = mapped_column(Date)
    code: Mapped[str] = mapped_column(String(4))  # Form 4 transaction code: P, S, A, ...
    # Form 4 "made pursuant to a Rule 10b5-1(c) plan" checkbox: pre-scheduled
    # trades carry no timing signal. None = filed before we parsed the flag
    # (backfill with `python -m app.cli backfill-10b51`).
    is_10b5_1: Mapped[bool | None] = mapped_column(default=None)
    # When the Form 4 became public (point-in-time) and which form it was:
    # a 4/A amendment replaces the original's rows instead of adding to them.
    # None = ingested before these were recorded.
    filing_date: Mapped[date | None] = mapped_column(Date)
    form: Mapped[str | None] = mapped_column(String(8))
    shares: Mapped[float | None] = mapped_column(Float)
    price: Mapped[float | None] = mapped_column(Float)
    value: Mapped[float | None] = mapped_column(Float)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    source: Mapped[str] = mapped_column(String(32), default="sec_edgar")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactPrice(Base):
    __tablename__ = "fact_price"

    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), default="yfinance")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SeenFiling(Base):
    """SEC accessions already fetched and parsed (with or without rows we
    keep), so daily ingestion never downloads the same document twice."""

    __tablename__ = "seen_filing"

    accession_no: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactPriceAlt(Base):
    """Daily closes from an independent second source (Tiingo, opt-in) used
    only to cross-check fact_price — never read by scoring or swing."""

    __tablename__ = "fact_price_alt"

    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True, default="tiingo")
    close: Mapped[float | None] = mapped_column(Float)  # raw close
    adj_close: Mapped[float | None] = mapped_column(Float)  # split+dividend adjusted
    volume: Mapped[float | None] = mapped_column(Float)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactFundamentals(Base):
    __tablename__ = "fact_fundamentals"
    __table_args__ = (UniqueConstraint("ticker", "as_of", name="uq_fundamentals_ticker_asof"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    revenue_growth_yoy: Mapped[float | None] = mapped_column(Float)
    gross_margin: Mapped[float | None] = mapped_column(Float)
    operating_margin: Mapped[float | None] = mapped_column(Float)
    debt_to_equity: Mapped[float | None] = mapped_column(Float)
    pe: Mapped[float | None] = mapped_column(Float)
    forward_pe: Mapped[float | None] = mapped_column(Float)
    market_cap: Mapped[float | None] = mapped_column(Float)
    # Screener inputs
    current_ratio: Mapped[float | None] = mapped_column(Float)
    total_cash: Mapped[float | None] = mapped_column(Float)
    quarterly_operating_cashflow: Mapped[float | None] = mapped_column(Float)
    insider_ownership_pct: Mapped[float | None] = mapped_column(Float)
    next_earnings_date: Mapped[date | None] = mapped_column(Date)
    # Exchange-reported short interest (FINRA, settled twice a month) as
    # relayed by yfinance; short_interest_date = the settlement date it covers.
    shares_short: Mapped[float | None] = mapped_column(Float)
    short_pct_float: Mapped[float | None] = mapped_column(Float)  # fraction, 0.12 = 12%
    days_to_cover: Mapped[float | None] = mapped_column(Float)
    short_interest_date: Mapped[date | None] = mapped_column(Date)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    source: Mapped[str] = mapped_column(String(32), default="yfinance")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiReport(Base):
    __tablename__ = "ai_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    accession_no: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    report_md: Mapped[str] = mapped_column(Text)
    # provenance: which 10-K sections were analyzed and how much of each
    sections_meta: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)


class Score(Base):
    __tablename__ = "score"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    total: Mapped[float] = mapped_column(Float)
    # Per-component breakdown: value, weight, contribution, inputs, source,
    # data timestamps — the "why this score" provenance record.
    components: Mapped[dict[str, Any]] = mapped_column(JsonCol)


class Alert(Base):
    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # congress_trade | insider_trade | score_cross
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    # natural key of the triggering event — makes detection idempotent
    dedupe_key: Mapped[str] = mapped_column(String(255), unique=True)
    seen: Mapped[bool] = mapped_column(default=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)


class IngestionRun(Base):
    __tablename__ = "ingestion_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | ok | error
    rows_upserted: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    # Outbound data calls made during the run (ingestion.calls): totals plus a
    # per-host breakdown {host: {ok, failed, statuses: {code: n}, errors: [...]}}.
    # NULL on runs recorded before call tracking existed.
    calls_ok: Mapped[int | None] = mapped_column(Integer)
    calls_failed: Mapped[int | None] = mapped_column(Integer)
    call_detail: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)


class SwingIdea(Base):
    """One mechanically generated swing trade plan. Everything needed to
    explain it is frozen at creation: the regime, every signal with its source
    and date, the sizing arithmetic, and what data was missing."""

    __tablename__ = "swing_idea"
    __table_args__ = (
        UniqueConstraint("ticker", "side", "created_on", name="uq_swing_idea_ticker_side_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_on: Mapped[date] = mapped_column(Date, index=True)  # date of the price bar used
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    side: Mapped[str] = mapped_column(String(8))  # long | short
    regime: Mapped[str] = mapped_column(String(16))  # favorable | neutral | defensive | unknown
    entry: Mapped[float] = mapped_column(Float)
    stop: Mapped[float] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float)
    risk_per_share: Mapped[float] = mapped_column(Float)
    shares: Mapped[int] = mapped_column(Integer)
    risk_amount: Mapped[float] = mapped_column(Float)
    position_value: Mapped[float] = mapped_column(Float)
    reward_risk: Mapped[float] = mapped_column(Float)
    invalidation: Mapped[str] = mapped_column(Text)
    signals: Mapped[list[dict[str, Any]]] = mapped_column(JsonCol)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JsonCol)
    missing: Mapped[list[str]] = mapped_column(JsonCol)
    # technical inputs + sizing breakdown: the "how were these levels computed" record
    plan: Mapped[dict[str, Any]] = mapped_column(JsonCol)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    outcome: Mapped["SwingIdeaOutcome | None"] = relationship(
        back_populates="idea", uselist=False, cascade="all, delete-orphan"
    )


class SwingIdeaOutcome(Base):
    """What happened after the idea, evaluated automatically on daily bars:
    stop, target, invalidation (close through the 50-day MA) or expiry."""

    __tablename__ = "swing_idea_outcome"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idea_id: Mapped[int] = mapped_column(ForeignKey("swing_idea.id"), unique=True)
    # open|target|stop|invalidated|expired|skipped (next open already through stop/target)
    status: Mapped[str] = mapped_column(String(16), default="open")
    fill_price: Mapped[float | None] = mapped_column(Float)  # next session's open + slippage
    fill_date: Mapped[date | None] = mapped_column(Date)
    exit_date: Mapped[date | None] = mapped_column(Date)
    exit_price: Mapped[float | None] = mapped_column(Float)
    # realized R when closed, mark-to-market R at the last close while open
    r_multiple: Mapped[float | None] = mapped_column(Float)
    mfe_r: Mapped[float | None] = mapped_column(Float)  # best excursion, in R
    mae_r: Mapped[float | None] = mapped_column(Float)  # worst excursion, in R
    bars_held: Mapped[int] = mapped_column(Integer, default=0)
    last_price_date: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    idea: Mapped[SwingIdea] = relationship(back_populates="outcome")


class FactFiling(Base):
    """SEC filings index (8-K with item codes, 10-Q, 10-K) from the
    data.sec.gov submissions feed: the catalyst calendar. filing_date is when
    it became public — the point-in-time key."""

    __tablename__ = "fact_filing"

    accession_no: Mapped[str] = mapped_column(String(32), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    cik: Mapped[str | None] = mapped_column(String(10))
    form: Mapped[str] = mapped_column(String(16))
    filing_date: Mapped[date] = mapped_column(Date, index=True)
    report_date: Mapped[date | None] = mapped_column(Date)
    items: Mapped[str | None] = mapped_column(String(128))  # 8-K item codes, e.g. "2.02,9.01"
    primary_doc: Mapped[str | None] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(String(512))
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    source: Mapped[str] = mapped_column(String(32), default="sec_edgar")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactMacro(Base):
    """Daily macro/market series from FRED (keyless CSV download)."""

    __tablename__ = "fact_macro"

    series_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), default="fred")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SwingBriefArchive(Base):
    """One archived after-close brief per market date (the latest run of the
    day wins): what the desk said that day, frozen."""

    __tablename__ = "swing_brief_archive"

    as_of: Mapped[date] = mapped_column(Date, primary_key=True)
    regime: Mapped[str] = mapped_column(String(16))
    new_ideas: Mapped[int] = mapped_column(Integer, default=0)
    markdown: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonCol)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactContract(Base):
    """Federal contract awards from USAspending.gov (keyless API), matched to
    a tracked ticker by recipient name — an imperfect join, so every row
    keeps the recipient name it matched on."""

    __tablename__ = "fact_contract"

    award_id: Mapped[str] = mapped_column(String(128), primary_key=True)  # generated_internal_id
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    recipient_name: Mapped[str | None] = mapped_column(String(255))
    amount: Mapped[float | None] = mapped_column(Float)
    start_date: Mapped[date | None] = mapped_column(Date, index=True)
    end_date: Mapped[date | None] = mapped_column(Date)
    agency: Mapped[str | None] = mapped_column(String(255))
    sub_agency: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JsonCol)
    source: Mapped[str] = mapped_column(String(32), default="usaspending")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactFundHolding(Base):
    """One position from a tracked fund's 13F-HR information table,
    aggregated per (filing, CUSIP, put/call). Ticker is mapped from the
    issuer name when it matches a known company; otherwise left empty."""

    __tablename__ = "fact_fund_holding"
    __table_args__ = (
        UniqueConstraint("accession_no", "cusip", "put_call", name="uq_fund_holding_acc_cusip_pc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fund_cik: Mapped[str] = mapped_column(String(10), index=True)
    fund_name: Mapped[str] = mapped_column(String(128))
    accession_no: Mapped[str] = mapped_column(String(32), index=True)
    period: Mapped[date] = mapped_column(Date, index=True)  # quarter end the report covers
    filing_date: Mapped[date] = mapped_column(Date)  # when it became public (~45 days later)
    cusip: Mapped[str] = mapped_column(String(12))
    issuer: Mapped[str] = mapped_column(String(255))
    title_class: Mapped[str | None] = mapped_column(String(128))
    ticker: Mapped[str | None] = mapped_column(String(12), index=True)
    value: Mapped[float | None] = mapped_column(Float)  # USD
    shares: Mapped[float | None] = mapped_column(Float)
    put_call: Mapped[str] = mapped_column(String(8), default="")  # "" | PUT | CALL
    source: Mapped[str] = mapped_column(String(32), default="sec_edgar_13f")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BacktestRun(Base):
    """A point-in-time simulation of the swing rules over past sessions. Kept
    apart from live ideas (nothing is written to swing_idea), so a backtest
    never pollutes the real track record."""

    __tablename__ = "backtest_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    start: Mapped[date] = mapped_column(Date)
    end: Mapped[date] = mapped_column(Date)
    universe_source: Mapped[str] = mapped_column(String(32))  # universe_file | targets | explicit
    universe_size: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(JsonCol)  # the swing rules used
    summary: Mapped[dict[str, Any]] = mapped_column(JsonCol)


class FactXbrl(Base):
    """As-reported financial statement facts from SEC XBRL companyfacts.

    One row per (tag, unit, period, filing) — but only when the value is new
    or differs from what the previous filing said for the same period, so
    the dozens of identical prior-period comparatives each 10-K/10-Q repeats
    are not stored, while restatements are (with their own `filed` date).
    Point-in-time reads use `filed` strictly before the as-of date."""

    __tablename__ = "fact_xbrl"
    __table_args__ = (
        UniqueConstraint("ticker", "tag", "unit", "period_end", "days", "filed",
                         name="uq_fact_xbrl_fact"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(12), index=True)
    tag: Mapped[str] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(16))
    period_start: Mapped[date | None] = mapped_column(Date)  # None = instant (balance sheet)
    period_end: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer)  # duration in days, 0 for instants
    value: Mapped[float] = mapped_column(Float)
    form: Mapped[str | None] = mapped_column(String(16))
    fy: Mapped[int | None] = mapped_column(Integer)
    fp: Mapped[str | None] = mapped_column(String(8))
    filed: Mapped[date] = mapped_column(Date)
    accn: Mapped[str | None] = mapped_column(String(32))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FactCorporateAction(Base):
    """Splits and cash dividends (yfinance), so as-reported share counts can be
    put on today's split basis and the split-only close rebuilt from the
    split+dividend-adjusted series stored in fact_price."""

    __tablename__ = "fact_corporate_action"

    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)  # split | dividend
    value: Mapped[float] = mapped_column(Float)  # split ratio (4.0 = 4:1) or $ per share
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
