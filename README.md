# InvTrack — personal stock research dashboard

InvTrack aggregates **free, public data sources** — congressional trading
disclosures (STOCK Act), SEC EDGAR Form 4 insider trades, and
fundamentals/prices — into a single dashboard with a configurable composite
signal score (0–100) per ticker, with full provenance for every number.

> ## ⚠️ Disclaimer
> InvTrack is a **personal research aid, not financial advice**. Swing trade
> plans are mechanical outputs of rules you configure, not recommendations. Congressional trading disclosures are
> **legally delayed by up to 45 days**, so every congressional signal is
> lagging by design. The Senate/House Stock Watcher datasets are
> community-maintained — verify any signal you care about against the
> official sources ([efdsearch.senate.gov](https://efdsearch.senate.gov),
> [disclosures-clerk.house.gov](https://disclosures-clerk.house.gov),
> [sec.gov](https://www.sec.gov)) before acting on it.

## Architecture

- **Backend** — FastAPI + SQLAlchemy 2 + Alembic (`backend/`). Ingestion jobs
  are idempotent, isolated per source (one broken source never blocks the
  rest), and every run is recorded in an `ingestion_run` audit table. Every
  fact row keeps its raw source payload (bronze layer) for provenance.
- **Database** — Postgres (Supabase) in production, SQLite for zero-setup
  local development. Controlled entirely by `DATABASE_URL`.
- **Frontend** — Vite + React + TypeScript + Tailwind (`frontend/`), with a
  persistent disclaimer banner, a watchlist dashboard, and a per-ticker
  detail page that explains exactly why a score is what it is.

### Data sources (all free)

| Signal | Source | Notes |
|---|---|---|
| Ticker ↔ CIK map | [SEC company_tickers.json](https://www.sec.gov/files/company_tickers.json) | official |
| Senate trades | official [efdsearch.senate.gov](https://efdsearch.senate.gov) PTRs | electronic filings parsed directly from the Senate's search system; lagging ≤45 days by law |
| House trades | Stock Watcher-shaped JSON via `HOUSE_DATA_URL` | original community bucket defunct (July 2026); official House PTRs are PDFs — see note below |
| Insider trades (Form 4) | SEC EDGAR (`data.sec.gov` submissions + Form 4 XML) | official, filed within 2 business days |
| Fundamentals & prices | yfinance | unofficial; failures isolated per ticker |

The SEC asks automated clients to identify themselves — set
`SEC_EDGAR_USER_AGENT` to your name + email. Requests to sec.gov are
throttled well below their 10 req/s guidance.

## Quick start (local, SQLite, no keys)

```bash
# backend
cd backend
./setup.sh                            # creates .venv pinned to public PyPI (ignores corporate pip config)
cp ../.env.example ../.env            # edit SEC_EDGAR_USER_AGENT
.venv/bin/alembic upgrade head        # create the schema
.venv/bin/python -m app.cli seed-demo # optional: synthetic demo data, no network
.venv/bin/uvicorn app.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                           # http://localhost:5173, proxies /api to :8000
```

Working on a machine with corporate package registries (CodeArtifact,
Artifactory, …)? This project stays isolated from them: `backend/setup.sh`
writes a venv-scoped `pip.conf` pinned to public PyPI (and installs with the
index pinned on the command line, which overrides env vars too), and
`frontend/.npmrc` pins npm to the public registry. The only remaining
gotcha is a globally exported `PIP_INDEX_URL`/`PIP_EXTRA_INDEX_URL` in your
shell profile — that would override the venv config on later manual
`pip install` runs, so unset it or scope it to work directories.

## Using Supabase

1. Create a Supabase project and copy the **Session pooler** connection
   string (Dashboard → Project Settings → Database).
2. In `.env`, set
   `DATABASE_URL=postgresql+psycopg://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres`
3. `cd backend && .venv/bin/alembic upgrade head` — the schema (JSONB
   included) is created on Supabase. Everything else is identical.

## Ingesting real data

```bash
cd backend
.venv/bin/python -m app.cli ingest tickers   # SEC ticker/CIK map (~10k rows) — run once first
# add tickers to your watchlist (via the UI or POST /api/watchlist), then:
.venv/bin/python -m app.cli ingest all       # congress + insider + fundamentals + prices, then rescores
```

Or from the UI/API: `POST /api/ingest/all`. Each run is logged —
`GET /api/ingest/runs` (or the UI's refresh status) shows per-source
status/errors. Ingestion is failure-isolated at every level: chambers,
tickers and individual filings are ingested independently, so e.g. the
Senate dataset going offline still lets House trades land.

> **Congressional source status (July 2026):** the community Stock Watcher
> projects are dead, so **senate trades are now ingested from the official
> efdsearch.senate.gov directly** — session/CSRF handshake, paged PTR search
> over the lookback window, and per-report HTML table parsing (paper filings
> are scanned images and skipped). **House trades remain without a live free
> source**: official House PTRs are PDFs on disclosures-clerk.house.gov and
> need a dedicated PDF parser (roadmap). Until then the house side reports an
> error in the run log, the senate side still lands, and if both chambers are
> ever empty the composite score renormalizes over insider + fundamentals. If
> you find a live Stock Watcher-shaped mirror for house data, set
> `HOUSE_DATA_URL` in `.env`. Ingestion only pulls congress/insider/fundamentals/prices for
tickers on your watchlist to stay well inside free-tier rate limits.
Re-run `ingest all` on whatever cadence you like (e.g. a daily cron) — jobs
are idempotent.

## Composite score

Weights and thresholds live in [`backend/scoring.yaml`](backend/scoring.yaml)
— tune them freely; this is a research aid, not a black box.

- **Fundamentals (0.35)** — banded sub-scores for revenue growth, operating
  margin, debt/equity, P/E.
- **Congress (0.30)** — recency-decayed net dollar flow of congressional
  buys vs sells (decay on *disclosure* date, because the data is lagging),
  plus a bonus when ≥3 members trade the same direction within 30 days.
- **Insider (0.20)** — Form 4 open-market buys minus discounted sells
  (insider selling is noisy; buying is the signal), with a multi-insider
  cluster bonus. Officer buys are weighted above unaffiliated filers
  (`officer_weight`), and sales flagged as pre-scheduled **Rule 10b5-1 plan
  trades are excluded entirely** — they carry no timing signal. Rows ingested
  before the flag existed can be backfilled with
  `python -m app.cli backfill-10b51` (re-fetches the filings from EDGAR).
- **Momentum (0.15)** — price vs its own 50/200-day moving averages **plus
  relative strength vs the benchmark** (up 5% while the market is up 20% is
  lagging, not leading); trend confirmation, not prediction. Falls back to
  MA-only when benchmark history is missing.

Fundamentals also get a **trend adjustment**: when an older snapshot (≥60
days) exists, a metric that improved/deteriorated by ≥2pp gets a band bonus
or penalty — a company whose margin just inflected up no longer scores the
same as one collapsing to the same level.

Every ticker page also shows a **score timeline** (last computation per day,
with per-component contribution deltas — "why did my score change"), and
**risk flags** computed independently of the score: insider selling clusters,
congressional net selling, price below the 200-day average, deep drawdowns,
short cash runway, and earnings scheduled within 14 days (a binary event that
can invalidate any research done today). Serious flags also fire an alert the
first time they appear on a watchlist ticker.

## Track record — does the score work?

The **Track record** page makes InvTrack grade its own homework: every stored
score is joined with what the price actually did 30/90 days later, measured as
**excess return over the benchmark** (`benchmark_ticker` in `scoring.yaml`,
default SPY — its prices are ingested automatically). It shows, per score band
(bullish/neutral/bearish), the sample count, average excess return and
market-beat rate, plus a per-component read (top-third vs bottom-third
component scores) so you can see which signals carry weight and retune
`scoring.yaml` accordingly. Below it, a **politician leaderboard** ranks every
member by the excess return following their disclosed buys — and members with
a proven, measurable record get proportionally more weight in the congress
component (`congress.member_weighting`, on by default; members without enough
history always weigh 1.0). Small samples are reported as insufficient, never
dressed up as proof.

## Auto-refresh & alerts

A background scheduler ingests all sources, rescores, and runs alert
detection Tuesday to Saturday — each run picks up the previous US session
(`AUTO_REFRESH_ENABLED` / `AUTO_REFRESH_HOUR` in `.env`, default 07:00). Alerts fire for: new congressional trades on watchlist
tickers, new insider Form 4 buys/sells, and composite-score crossings of the
60/40 bands. They appear in the dashboard's **Activity** feed (with an unread
badge in the header) and can optionally be pushed to any JSON webhook via
`ALERT_WEBHOOK_URL` — Slack incoming webhooks, Discord webhooks, and ntfy
topics all work as-is. Detection is idempotent (each alert is keyed to its
triggering event), so re-running ingestion never duplicates alerts.

If a component has no data its weight is renormalized across the components
that do, and the stored breakdown marks it `missing` — a score is never
silently dragged down by an empty source. Every score row stores the full
per-component breakdown (value, weight, contribution, inputs, source, data
timestamps) so the UI can always answer "why is this score what it is?".

## Market-wide insider discovery

The dashboard's second Radar — **"insiders are buying"** — comes from a scan
of EDGAR's official daily index of *every* Form 4 filed, keeping open-market
purchases (code P) of at least `INSIDER_SCAN_MIN_BUY` (default $25k). When two
or more distinct insiders of the same company buy within 30 days, the ticker
surfaces automatically and gets fundamentals/prices/scores like any other
discovery candidate — this is how the tool finds stocks you've never searched
for. The scan runs with the daily refresh and takes ~30 minutes of throttled,
SEC-etiquette crawling per trading day (`INSIDER_SCAN_ENABLED=false` to opt
out). Rows are stored with source `sec_edgar_scan` and full raw provenance,
idempotent per filing.

## Swing desk (days-to-weeks, long and short)

The **Swing** page is an after-close brief built as a funnel:

1. **Market regime** — seven signals each vote +1/0/−1: SPY vs its 200-day and
   50-day averages, the 50/200 cross, breadth across the 11 SPDR sector ETFs,
   realized volatility vs its 1-year median, and two FRED macro series
   (high-yield credit spreads widening/easing over 3 months, VIX level). The
   average vote of the signals that have data → `favorable`, `neutral` or
   `defensive`. The regime sets a
   risk multiplier per side (`regime_policy`): e.g. shorts off in a favorable
   market, longs off in a defensive one.
2. **Sector strength** — sector ETFs ranked by relative strength vs SPY
   (1-month + 3-month excess return); top third leads, bottom third lags.
3. **Setups** — the trend is the gate (price on the right side of its 50-day
   average, averages stacked, beating/lagging the market). Then sector, insiders
   (Form 4), congress, fundamentals and **catalysts** each vote pro/con with
   source and date. Catalysts come from SEC 8-K item codes: a red-flag item in the
   last 30 days (restatement 4.02, delisting 3.01, impairment 2.06, bankruptcy
   1.03...) votes against; otherwise the price reaction to the latest earnings
   release (Item 2.02) votes in its own direction (post-earnings drift).
   Missing data is listed, never counted.
4. **Trade plan** — entry (last close), stop = 2×ATR, target = 2R, size from
   fixed-fractional risk (1% of the account × regime × side multipliers, capped
   per position). Shorts: half risk, tighter cap, skip earnings by default.
   Invalidation: a close through the 50-day average.
5. **Outcomes & review** — every idea is graded automatically on daily bars
   (stop, target, invalidation, time stop; gaps through the stop exit at the
   open) and the review reports R multiples by side, regime, exit and by which
   signal categories supported the trade.

Two extra keyless sources feed this: `ingest filings` (the data.sec.gov
submissions feed — 8-K with item codes, 10-Q, 10-K; also shown on each ticker
page and as risk flags) and `ingest macro` (FRED CSV download, no API key). Both
run as part of `ingest all`. So does `ingest contracts`: federal contract
awards from USAspending.gov (keyless), matched by company name — new awards
worth ≥0.5% of market cap add a bullish **contracts** vote.

`ingest funds` reads the latest 13F-HR filings of the managers listed under
`funds.tracked` in `scoring.yaml` (SEC EDGAR, keyless) and shows what each one
added, reduced, opened or exited on the **Funds** page and on every ticker page.
13Fs are filed up to 45 days after quarter end, so this is context, not a vote.

Optional: set `TIINGO_API_KEY` (free tiingo.com account) and `ingest tiingo`
pulls a second, independent price feed. The Data health page then compares
every yfinance close with it and warns when they disagree by more than 2%
(usually a missed split or dividend adjustment). Without the key it's skipped.

Every refused setup shows why (no trend, weak support, blocked by regime,
earnings blackout, illiquid...). All rules live under `swing:` in
`backend/scoring.yaml` — set `account_size` to your own. The pipeline runs after
every ingest and on the daily schedule. Ideas are also capped as a
portfolio (`swing.portfolio`: total open risk, ideas per sector). Run
`python -m app.cli backtest --years 5` (or the button on the Swing page) to
replay the rules over five years of prices — ideally with `UNIVERSE_FILE`
pointing at a fixed list such as the S&P 500. Also:

```bash
.venv/bin/python -m app.cli swing                    # grade + generate today, print the brief
.venv/bin/python -m app.cli swing-replay --days 180  # point-in-time replay of past sessions
curl localhost:8000/api/swing/brief.md               # the brief as markdown
```

Each live run also archives the day's brief (Swing page → Archive). For
Obsidian: `python -m app.cli export-vault --dir ../vault` (or the "Download
Obsidian vault" button) writes linked notes — `Briefs/`, `Ideas/` (frontmatter
for Dataview), `Tickers/` hubs. Generated files are overwritten on each export;
keep your own theses in separate notes that link to them.

The replay only uses data knowable on each day (prices up to that date, Form 4s
2 days after the trade, congress on disclosure date, scores by timestamp) — but
fundamentals snapshots and congress/insider history only go back as far as you
have ingested, so treat early replays as rough.

## Screener

The **Screener** page runs every tracked + Radar ticker through an
aggressive-growth quantitative filter (thresholds in
[`backend/scoring.yaml`](backend/scoring.yaml) under `screener:`): market cap
$50M–$2B, avg daily volume ≥150k, revenue growth ≥25%, gross margin ≥60%,
current ratio ≥1.5, cash runway ≥4 quarters, insider ownership ≥10%. All
inputs come from free sources (yfinance + ingested prices); a criterion with
no data reports **unknown**, never a silent verdict. Congress-sourced
candidates are mostly mega-caps and will fail the size criterion — that's the
filter working as intended.

To screen beyond watchlist + discovery names, point `UNIVERSE_FILE` at a text
file of tickers (one per line — e.g. an S&P 500 or Russell constituents list
you drop in): they're added to fundamentals/prices ingestion (capped by
`UNIVERSE_LIMIT`, default 200, to respect free-tier rate limits) and flow into
the screener automatically.

## AI filing analysis (optional, paid)

With `ANTHROPIC_API_KEY` set in `.env`, every ticker page (and the screener)
gets an **"Analyze latest 10-K"** button: InvTrack pulls Items 1 / 1A / 7 of
the company's latest 10-K from SEC EDGAR (free, official) and has Claude write
a forensic-accountant-style review — customer concentration, litigation,
going-concern language, moat quality, management tone — with a "what to verify
next" list. The model never computes financial numbers (those come from the
structured pipeline) and every report carries its model, filing accession and
date. Reports are cached per filing, so cost is ~$0.25–0.50 per *new* 10-K
analyzed (Opus 4.8; configurable via `ANALYSIS_MODEL`). Leave the key unset
and the feature is fully disabled — everything else stays free.

## Tests

```bash
cd backend && .venv/bin/python -m pytest tests
```

## Roadmap (from the project spec, not yet built)

Reddit/VADER sentiment, GDELT news, FRED macro context, alerting
(webhook/Telegram), APScheduler-based scheduled ingestion, portfolio-level
concentration checks, position-sizing helper.
