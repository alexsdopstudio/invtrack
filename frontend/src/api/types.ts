export interface DashboardRow {
  ticker: string;
  name: string | null;
  sector: string | null;
  notes: string | null;
  score: number | null;
  score_computed_at: string | null;
  components: Record<string, ScoreComponent> | null;
  last_close: number | null;
  last_congress_activity: string | null;
  last_insider_activity: string | null;
  sparkline: number[];
  risk_count: number;
}

export interface ScoreComponent {
  status: "ok" | "missing";
  score?: number;
  weight: number;
  normalized_weight: number;
  contribution: number;
  source?: string;
  data_as_of?: string;
  inputs?: Record<string, unknown>;
}

export interface ScoreOut {
  ticker: string;
  total: number | null;
  computed_at: string | null;
  components: Record<string, ScoreComponent> | null;
}

export interface TickerSearchResult {
  ticker: string;
  name: string | null;
  cik: string | null;
  on_watchlist: boolean;
}

export interface Fundamentals {
  ticker: string;
  as_of: string;
  revenue_growth_yoy: number | null;
  gross_margin: number | null;
  operating_margin: number | null;
  debt_to_equity: number | null;
  pe: number | null;
  forward_pe: number | null;
  market_cap: number | null;
  next_earnings_date: string | null;
  shares_short: number | null;
  short_pct_float: number | null;
  days_to_cover: number | null;
  short_interest_date: string | null;
  source: string;
}

export interface TickerDetail {
  ticker: string;
  name: string | null;
  sector: string | null;
  cik: string | null;
  on_watchlist: boolean;
  notes: string | null;
  fundamentals: Fundamentals | null;
  score: ScoreOut | null;
}

export interface CongressTrade {
  chamber: string;
  member: string;
  ticker: string;
  transaction_date: string;
  disclosure_date: string | null;
  tx_type: string;
  amount_low: number | null;
  amount_high: number | null;
  source: string;
}

export interface InsiderTrade {
  accession_no: string;
  ticker: string;
  insider_name: string | null;
  insider_title: string | null;
  is_officer: boolean | null;
  is_director: boolean | null;
  transaction_date: string;
  code: string;
  shares: number | null;
  price: number | null;
  value: number | null;
  source: string;
}

export interface PricePoint {
  date: string;
  close: number | null;
}

export interface IdeaRow {
  ticker: string;
  name: string | null;
  sector: string | null;
  score: number | null;
  components: Record<string, ScoreComponent> | null;
  buys: number;
  sells: number;
  buyers: number;
  last_activity: string | null;
  net_dollars: number;
  last_close: number | null;
  sparkline: number[];
}

export interface PriceStats {
  ticker: string;
  cagr_1y: number; // last 365 days
  annual_vol: number; // last 365 days
  max_drawdown: number; // last 365 days
  cagr_full: number; // whole ingested history
  max_drawdown_full: number;
  full_years: number;
  atr_14: number | null;
  last_close: number;
  data_points: number;
  first_date: string;
  last_date: string;
}

export interface ScreenerCriterion {
  value: number | null;
  threshold: Record<string, number>;
  status: "pass" | "fail" | "unknown";
}

export interface ScreenerRow {
  ticker: string;
  name: string | null;
  sector: string | null;
  criteria: Record<string, ScreenerCriterion>;
  passed: number;
  failed: number;
  unknown: number;
  data_as_of: string | null;
}

export interface AiReport {
  ticker: string;
  accession_no: string;
  model: string;
  created_at: string;
  report_md: string;
  sections_meta: Record<string, unknown> | null;
}

export interface Health {
  status: string;
  disclaimer: string;
  ai_analysis_enabled: boolean;
  auto_refresh_enabled: boolean;
  next_auto_refresh: string | null;
}

export interface AlertItem {
  id: number;
  created_at: string;
  ticker: string;
  kind: "congress_trade" | "insider_trade" | "score_cross" | "risk_flag";
  title: string;
  body: string;
  seen: boolean;
}

export interface RiskFlag {
  id: string;
  severity: "warning" | "serious";
  label: string;
  detail: string;
}

export interface ScoreHistoryEntry {
  date: string;
  total: number;
  contributions: Record<string, number>;
  deltas: Record<string, number> | null;
  total_delta: number | null;
}

export interface IngestionRun {
  id: number;
  source: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  rows_upserted: number;
  error: string | null;
  calls_ok: number | null;
  calls_failed: number | null;
  call_detail: Record<string, { ok: number; failed: number; statuses: Record<string, number>; errors: string[] }> | null;
}

export interface IngestHost {
  host: string;
  ok: number;
  failed: number;
  statuses: Record<string, number>;
  errors: string[];
}

export interface IngestDay {
  date: string;
  runs: number;
  ok_runs: number;
  error_runs: number;
  rows: number;
  calls_ok: number;
  calls_failed: number;
  sources_failing: string[];
}

export type IngestCellStatus = "ok" | "partial" | "mixed" | "error" | "running";

export interface IngestCell {
  date: string;
  source: string;
  status: IngestCellStatus;
  runs: number;
  ok_runs: number;
  error_runs: number;
  rows: number;
  calls_ok: number;
  calls_failed: number;
  tracked: boolean;
  last_error: string | null;
  last_run_id: number | null;
  hosts: IngestHost[];
}

export interface IngestDaily {
  start: string;
  end: string;
  days_requested: number;
  sources: string[];
  totals: {
    runs: number;
    ok_runs: number;
    error_runs: number;
    calls_ok: number;
    calls_failed: number;
    call_success_rate: number | null;
  };
  days: IngestDay[];
  cells: IngestCell[];
  hosts: IngestHost[];
}

export interface TrackRecordHorizon {
  n: number;
  mean_excess: number | null;
  ci95: number | null;
  hit_rate: number | null;
}

export interface TrackRecordBand {
  band: "bearish" | "neutral" | "bullish";
  horizons: Record<string, TrackRecordHorizon>;
}

export interface TrackRecordComponent {
  component: string;
  n: number;
  horizon_days: number;
  bottom_mean_excess: number | null;
  top_mean_excess: number | null;
  spread: number | null;
}

export interface TrackRecordSummary {
  benchmark: string;
  as_of: string;
  samples: number;
  raw_observations: number;
  insufficient_data: boolean;
  min_samples: number;
  bands: TrackRecordBand[];
  components: TrackRecordComponent[];
  note: string;
}

export interface PoliticianRow {
  chamber: "senate" | "house";
  member: string;
  trades: number;
  buys: number;
  sells: number;
  tickers: number;
  measured_buys: number;
  horizon_days: number;
  mean_excess: number | null;
  hit_rate: number | null;
  weight: number;
  last_activity: string | null;
}

export interface InsiderIdeaRow {
  ticker: string;
  name: string | null;
  sector: string | null;
  score: number | null;
  components: Record<string, unknown> | null;
  buyers: number;
  buys: number;
  total_value: number;
  last_activity: string | null;
  last_close: number | null;
  sparkline: number[];
}

// --- swing layer (mirrors app/schemas.py) -----------------------------------

export type Direction = 1 | 0 | -1 | null;

export interface RegimeSignal {
  id: string;
  label: string;
  direction: Direction;
  value: number | null;
  detail: string;
  source: string;
  as_of: string | null;
}

export interface Regime {
  as_of: string | null;
  benchmark: string;
  regime: "favorable" | "neutral" | "defensive" | "unknown";
  points: number;
  max_points: number;
  ratio: number;
  signals: RegimeSignal[];
  policy: { long: number; short: number };
  thresholds: Record<string, number>;
}

export interface SectorRow {
  sector: string;
  etf: string;
  status: "leading" | "neutral" | "lagging" | "missing";
  rank: number | null;
  rs: number | null;
  excess_fast: number | null;
  excess_slow: number | null;
  return_slow: number | null;
  above_ma50: boolean | null;
  as_of: string | null;
}

export interface SwingSignal {
  category: "technical" | "sector" | "insider" | "congress" | "fundamentals" | "catalyst" | "contracts";
  direction: Direction;
  stance: "pro" | "con" | "neutral" | null;
  label: string;
  detail: string;
  value: number | null;
  source: string;
  as_of: string | null;
}

export interface SwingWarning {
  id: string;
  label: string;
  detail: string;
  source: string;
}

export interface SwingOutcome {
  status: "open" | "target" | "stop" | "invalidated" | "expired" | "skipped";
  exit_date: string | null;
  exit_price: number | null;
  fill_price: number | null;
  fill_date: string | null;
  r_multiple: number | null;
  mfe_r: number | null;
  mae_r: number | null;
  bars_held: number;
  last_price_date: string | null;
}

export interface SwingIdea {
  id: number;
  created_on: string;
  ticker: string;
  side: "long" | "short";
  regime: string;
  entry: number;
  stop: number;
  target: number;
  risk_per_share: number;
  shares: number;
  risk_amount: number;
  position_value: number;
  reward_risk: number;
  invalidation: string;
  signals: SwingSignal[];
  warnings: SwingWarning[];
  missing: string[];
  plan: {
    inputs: Record<string, number | null>;
    sizing: Record<string, number | boolean>;
    entry_note: string;
    support: number;
    against: number;
    net_support: number;
  } & Record<string, unknown>;
  outcome: SwingOutcome | null;
}

export interface SwingSetup {
  ticker: string;
  as_of: string | null;
  status: string;
  side: "long" | "short" | null;
  reason: string | null;
  signals: SwingSignal[];
  warnings: SwingWarning[];
  missing: string[];
  support: number | null;
  against: number | null;
  net_support: number | null;
}

export interface SwingEvent {
  date: string;
  ticker: string;
  kind: string;
  label: string;
  source: string;
}

export interface SwingStats {
  n: number;
  hit_rate: number | null;
  avg_r: number | null;
  total_r: number | null;
}

export interface SwingReview {
  since: string | null;
  overall: SwingStats & {
    avg_win_r: number | null;
    avg_loss_r: number | null;
    worst_mae_r: number | null;
  };
  by_side: Record<string, SwingStats>;
  by_regime: Record<string, SwingStats>;
  by_exit: Record<string, SwingStats>;
  by_category: Record<string, { supported: SwingStats; not_supported: SwingStats }>;
  has_open_ideas: boolean;
  skipped: number;
}

export interface SwingBrief {
  as_of: string;
  regime: Regime;
  sectors: SectorRow[];
  events: SwingEvent[];
  recent_filings: RecentFiling[];
  new_ideas: SwingIdea[];
  open_ideas: SwingIdea[];
  recently_closed: SwingIdea[];
  setups: SwingSetup[];
  review: SwingReview;
  rules: Record<string, number>;
  markdown: string;
}

export interface FilingItem {
  code: string;
  label: string;
  polarity: number; // -1 red flag, 0 informational
  kind: "serious" | "warning" | "earnings" | "info";
}

export interface Filing {
  accession_no: string;
  form: string;
  filing_date: string;
  report_date: string | null;
  url: string | null;
  items: FilingItem[];
}

export interface RecentFiling {
  date: string;
  ticker: string;
  form: string;
  url: string | null;
  items: FilingItem[];
}

export interface DataIssue {
  id: string;
  severity: "error" | "warning";
  detail: string;
  date: string | null;
}

export interface DataHealth {
  market_date: string | null;
  cross_check: { source: string; tickers_checked: number; max_diff: number };
  summary: Record<"ok" | "warning" | "error", number>;
  tickers: {
    ticker: string;
    role: "tracked" | "market";
    status: "ok" | "warning" | "error";
    last_bar: string | null;
    issues: DataIssue[];
  }[];
  macro: { series_id: string; last_date: string; status: string }[];
  sources: {
    source: string;
    status: string;
    started_at: string;
    rows_upserted: number;
    error: string | null;
  }[];
}

export interface ArchivedBriefRow {
  as_of: string;
  regime: string;
  new_ideas: number;
  created_at: string;
}

export interface ArchivedBrief extends ArchivedBriefRow {
  markdown: string;
  payload: Record<string, unknown>;
}

export interface Contract {
  award_id: string;
  recipient_name: string | null;
  amount: number | null;
  start_date: string | null;
  end_date: string | null;
  agency: string | null;
  sub_agency: string | null;
  description: string | null;
  url: string | null;
}

export type FundChange = "new" | "added" | "reduced" | "held" | "exited";

export interface FundPosition {
  cusip: string;
  issuer: string;
  ticker: string | null;
  value: number | null;
  shares: number | null;
  prev_shares: number | null;
  weight: number;
  change: FundChange;
}

export interface Fund {
  fund_cik: string;
  fund_name: string;
  period: string;
  prev_period: string | null;
  filing_date: string;
  total_value: number;
  positions: FundPosition[];
  options: { issuer: string; ticker: string | null; put_call: string; value: number | null }[];
  source: string;
}

export interface TickerFund extends FundPosition {
  fund_cik: string;
  fund_name: string;
  period: string;
  filing_date: string;
}

export interface BacktestSummary {
  overall: SwingStats & { avg_win_r: number | null; avg_loss_r: number | null; max_drawdown_r: number };
  skipped: number;
  still_open: number;
  sessions: number;
  by_year: Record<string, SwingStats>;
  by_side: Record<string, SwingStats>;
  by_regime: Record<string, SwingStats>;
  by_exit: Record<string, SwingStats>;
  by_category: Record<string, { supported: SwingStats; not_supported: SwingStats }>;
  coverage: Record<string, Record<string, number | null>>;
  equity_curve: { date: string; equity_r: number }[];
  notes: string[];
}

export interface BacktestRun {
  id: number;
  created_at: string;
  start: string;
  end: string;
  universe_source: "universe_file" | "targets" | "explicit";
  universe_size: number;
  params: Record<string, unknown>;
  summary: BacktestSummary;
}
