import type {
  AiReport,
  AlertItem,
  ArchivedBrief,
  ArchivedBriefRow,
  CongressTrade,
  BacktestRun,
  Contract,
  Fund,
  TickerFund,
  DashboardRow,
  DataHealth,
  Filing,
  Health,
  IdeaRow,
  IngestDaily,
  IngestionRun,
  InsiderIdeaRow,
  InsiderTrade,
  PricePoint,
  PoliticianRow,
  PriceStats,
  RiskFlag,
  ScoreHistoryEntry,
  ScoreOut,
  ScreenerRow,
  SwingBrief,
  SwingIdea,
  SwingReview,
  TickerDetail,
  TickerSearchResult,
  TrackRecordSummary,
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status} ${res.statusText}: ${body}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const api = {
  health: () => request<Health>("/api/health"),
  scores: () => request<DashboardRow[]>("/api/scores"),
  ideas: () => request<IdeaRow[]>("/api/ideas"),
  insiderIdeas: () => request<InsiderIdeaRow[]>("/api/ideas/insider"),
  screener: () => request<ScreenerRow[]>("/api/screener"),
  trackRecord: () => request<TrackRecordSummary>("/api/track-record"),
  politicians: () => request<PoliticianRow[]>("/api/politicians"),
  alerts: (unseenOnly = false) =>
    request<AlertItem[]>(`/api/alerts?unseen_only=${unseenOnly}`),
  markAlertsSeen: () => request<{ marked: number }>("/api/alerts/seen", { method: "POST" }),
  scoreHistory: (ticker: string) =>
    request<ScoreHistoryEntry[]>(`/api/tickers/${ticker}/score-history`),
  risks: (ticker: string) => request<RiskFlag[]>(`/api/tickers/${ticker}/risks`),
  aiReport: (ticker: string) => request<AiReport>(`/api/analysis/${ticker}`),
  analyze: (ticker: string) => request<AiReport>(`/api/analysis/${ticker}`, { method: "POST" }),
  stats: (ticker: string) => request<PriceStats>(`/api/tickers/${ticker}/stats`),
  scoreBreakdown: (ticker: string) => request<ScoreOut>(`/api/scores/${ticker}`),
  searchTickers: (q: string) =>
    request<TickerSearchResult[]>(`/api/tickers/search?q=${encodeURIComponent(q)}`),
  tickerDetail: (ticker: string) => request<TickerDetail>(`/api/tickers/${ticker}`),
  congressTrades: (ticker: string) =>
    request<CongressTrade[]>(`/api/tickers/${ticker}/congress-trades`),
  insiderTrades: (ticker: string) =>
    request<InsiderTrade[]>(`/api/tickers/${ticker}/insider-trades`),
  prices: (ticker: string, days = 365) =>
    request<PricePoint[]>(`/api/tickers/${ticker}/prices?days=${days}`),
  addToWatchlist: (ticker: string) =>
    request("/api/watchlist", { method: "POST", body: JSON.stringify({ ticker }) }),
  removeFromWatchlist: (ticker: string) =>
    request(`/api/watchlist/${ticker}`, { method: "DELETE" }),
  ingest: (source: string) =>
    request<IngestionRun[]>(`/api/ingest/${source}`, { method: "POST" }),
  ingestRuns: (params: { day?: string; source?: string; limit?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.day) q.set("day", params.day);
    if (params.source) q.set("source", params.source);
    if (params.limit) q.set("limit", String(params.limit));
    const qs = q.toString();
    return request<IngestionRun[]>(`/api/ingest/runs${qs ? `?${qs}` : ""}`);
  },
  ingestDaily: (days = 30) => request<IngestDaily>(`/api/ingest/daily?days=${days}`),
  dataHealth: () => request<DataHealth>("/api/data-health"),
  contracts: (ticker: string) => request<Contract[]>(`/api/tickers/${ticker}/contracts`),
  funds: () => request<Fund[]>("/api/funds"),
  tickerFunds: (ticker: string) => request<TickerFund[]>(`/api/tickers/${ticker}/funds`),
  filings: (ticker: string) => request<Filing[]>(`/api/tickers/${ticker}/filings`),
  archivedBriefs: () => request<ArchivedBriefRow[]>("/api/swing/briefs"),
  archivedBrief: (asOf: string) => request<ArchivedBrief>(`/api/swing/briefs/${asOf}`),
  swingBrief: () => request<SwingBrief>("/api/swing/brief"),
  swingIdeas: (status: "all" | "open" | "closed" = "all") =>
    request<SwingIdea[]>(`/api/swing/ideas?status=${status}`),
  swingReview: () => request<SwingReview>("/api/swing/review"),
  latestBacktest: () => request<BacktestRun | null>("/api/swing/backtests/latest"),
  runBacktest: (years: number) => request<BacktestRun>(`/api/swing/backtest?years=${years}`, { method: "POST" }),
  swingRun: () => request<{ as_of: string; regime: string; created: number[]; closed: number[] }>(
    "/api/swing/run", { method: "POST" }),
};
