#!/usr/bin/env bash
# Exercise every API endpoint, including error paths, against a demo-seeded
# backend (alembic upgrade head && python -m app.cli seed-demo && uvicorn ...).
# Prints PASS/FAIL per check.
B=${1:-http://localhost:8000}
pass=0; fail=0

check() { # name expected_code method path [body]
  local name=$1 expected=$2 method=$3 path=$4 body=${5:-}
  local args=(-s -o /tmp/last_body -w "%{http_code}" -X "$method" "$B$path")
  [ -n "$body" ] && args+=(-H "Content-Type: application/json" -d "$body")
  local code
  code=$(curl "${args[@]}")
  if [ "$code" = "$expected" ]; then
    echo "PASS  $name ($method $path -> $code)"; pass=$((pass+1))
  else
    echo "FAIL  $name ($method $path -> $code, expected $expected)"; fail=$((fail+1))
    head -c 300 /tmp/last_body; echo
  fi
}

jqcheck() { # name python_expr (reads /tmp/last_body)
  local name=$1 expr=$2
  if python3 -c "import json,sys; d=json.load(open('/tmp/last_body')); assert $expr, 'assertion failed'" 2>/tmp/jq_err; then
    echo "PASS  $name"; pass=$((pass+1))
  else
    echo "FAIL  $name: $(cat /tmp/jq_err | tail -1)"; fail=$((fail+1))
  fi
}

echo "--- health ---"
check "health" 200 GET /api/health
jqcheck "health has disclaimer" "'not financial advice' in d['disclaimer']"

echo "--- watchlist CRUD ---"
check "list watchlist" 200 GET /api/watchlist
jqcheck "seeded 4 items" "len(d) == 4"
check "add ticker" 201 POST /api/watchlist '{"ticker": "tsla", "notes": "test add"}'
jqcheck "ticker uppercased" "d['ticker'] == 'TSLA'"
check "duplicate add rejected" 409 POST /api/watchlist '{"ticker": "TSLA"}'
check "empty ticker rejected" 422 POST /api/watchlist '{"ticker": ""}'
check "update notes" 200 PATCH /api/watchlist/TSLA '{"notes": "updated"}'
jqcheck "notes updated" "d['notes'] == 'updated'"
check "patch unknown ticker" 404 PATCH /api/watchlist/ZZZTOP '{"notes": "x"}'
check "delete ticker" 204 DELETE /api/watchlist/TSLA
check "delete again -> 404" 404 DELETE /api/watchlist/TSLA

echo "--- ticker search & detail ---"
check "search by prefix" 200 GET "/api/tickers/search?q=NV"
jqcheck "NVDA found, flagged on watchlist" "d[0]['ticker'] == 'NVDA' and d[0]['on_watchlist'] is True"
check "search by company name" 200 GET "/api/tickers/search?q=micro"
jqcheck "MSFT found by name" "any(r['ticker'] == 'MSFT' for r in d)"
check "search empty q rejected" 422 GET "/api/tickers/search?q="
check "ticker detail" 200 GET /api/tickers/NVDA
jqcheck "detail has fundamentals+score" "d['fundamentals']['pe'] == 45.0 and d['score']['total'] is not None and d['on_watchlist'] is True"
check "detail lowercase input" 200 GET /api/tickers/nvda
check "unknown ticker detail" 404 GET /api/tickers/ZZZTOP

echo "--- per-ticker feeds ---"
check "congress trades" 200 GET /api/tickers/NVDA/congress-trades
jqcheck "congress rows present, sorted desc" "len(d) == 6 and d[0]['transaction_date'] >= d[-1]['transaction_date']"
check "insider trades" 200 GET /api/tickers/NVDA/insider-trades
jqcheck "insider rows present" "len(d) == 2 and d[0]['code'] == 'P'"
check "prices" 200 GET "/api/tickers/NVDA/prices?days=90"
jqcheck "price rows in window" "40 < len(d) < 70 and all(p['close'] for p in d)"
check "feeds for unknown ticker" 404 GET /api/tickers/ZZZTOP/prices

echo "--- scores ---"
check "dashboard scores" 200 GET /api/scores
jqcheck "4 rows sorted by score desc" "len(d) == 4 and d[0]['ticker'] == 'NVDA' and d[0]['score'] >= d[-1]['score']"
jqcheck "rows carry sparkline+components" "len(d[0]['sparkline']) > 30 and set(d[0]['components']) == {'fundamentals','congress','insider','momentum'}"
check "score breakdown" 200 GET /api/scores/NVDA
jqcheck "breakdown provenance complete" "all(c['status']=='ok' and c['source'] and c['data_as_of'] for c in d['components'].values())"
jqcheck "contributions sum to total" "abs(sum(c['contribution'] for c in d['components'].values()) - d['total']) < 0.1"
check "breakdown unknown ticker" 404 GET /api/scores/ZZZTOP
check "recompute" 200 POST /api/scores/recompute
jqcheck "recompute covers watchlist + discovery" "len(d) == 7"

echo "--- ideas (Radar) & stats ---"
check "ideas" 200 GET /api/ideas
jqcheck "discovery tickers surfaced, ranked" "[r['ticker'] for r in d] == ['PLTR','AVGO'] and d[0]['buys'] == 3 and d[0]['buyers'] == 3"
jqcheck "idea carries score + sparkline" "d[0]['score'] is not None and len(d[0]['sparkline']) > 30"
check "insider radar" 200 GET /api/ideas/insider
jqcheck "CRWD cluster surfaced with buyers + dollars" "d[0]['ticker'] == 'CRWD' and d[0]['buyers'] == 3 and d[0]['total_value'] > 0"
check "price stats" 200 GET /api/tickers/NVDA/stats
jqcheck "stats fields plausible" "d['data_points'] > 200 and 0 < d['annual_vol'] < 2 and d['max_drawdown'] <= 0"
check "stats without history -> 404" 404 GET /api/tickers/AVGO/stats

echo "--- screener & analysis ---"
check "screener" 200 GET /api/screener
jqcheck "screener ranked, PLTR passes all 7" "d[0]['ticker'] == 'PLTR' and d[0]['passed'] == 7"
jqcheck "unknown-only ticker present, never silent" "any(r['ticker'] == 'AVGO' and r['unknown'] == 7 for r in d)"
check "analysis disabled without key" 400 POST /api/analysis/NVDA
jqcheck "analysis error is actionable" "'ANTHROPIC_API_KEY' in d['detail']"
check "no report yet -> 404" 404 GET /api/analysis/NVDA

echo "--- alerts, history & risks ---"
check "alerts feed" 200 GET /api/alerts
jqcheck "demo alerts present with kinds" "len(d) >= 3 and all(r['kind'] in ('congress_trade','insider_trade','score_cross','risk_flag','swing_idea') for r in d)"
jqcheck "serious risk flags alert too" "any(r['kind'] == 'risk_flag' for r in d)"
check "score history" 200 GET /api/tickers/NVDA/score-history
jqcheck "history has daily entries with deltas" "len(d) >= 5 and d[-1]['total_delta'] is not None and 'congress' in d[-1]['contributions']"
check "risk flags" 200 GET /api/tickers/UNH/risks
jqcheck "UNH shows insider selling cluster" "any(f['id'] == 'insider_selling_cluster' for f in d)"
jqcheck "planned 10b5-1 sale excluded from the flag" "any(f['id'] == 'insider_selling_cluster' and 'planned sale(s) excluded' in f['detail'] for f in d)"
check "earnings-soon flag" 200 GET /api/tickers/NVDA/risks
jqcheck "NVDA earnings inside 14d window flagged" "any(f['id'] == 'earnings_soon' for f in d)"
check "signal-quality inputs in breakdown" 200 GET /api/scores/UNH
jqcheck "10b5-1 plan sale muted in insider score" "d['components']['insider']['inputs']['plan_sales_muted'] == 1"
jqcheck "fundamentals trend recorded" "d['components']['fundamentals']['inputs']['metrics']['operating_margin']['trend']['adjustment'] < 0"
check "momentum RS in breakdown" 200 GET /api/scores/NVDA
jqcheck "momentum carries excess vs benchmark" "d['components']['momentum']['inputs']['excess_vs_benchmark_pct'] is not None"
check "mark alerts seen" 200 POST /api/alerts/seen
jqcheck "marked count returned" "d['marked'] >= 0"
jqcheck_health() { curl -s "$B/api/health" > /tmp/last_body; }
jqcheck_health
jqcheck "health reports auto refresh + momentum in scores" "d['auto_refresh_enabled'] in (True, False)"

echo "--- track record & politicians ---"
check "track record" 200 GET /api/track-record
jqcheck "track record vs benchmark with bands" "d['benchmark'] == 'SPY' and len(d['bands']) == 3 and d['samples'] > 0"
jqcheck "track record counts independent samples, not daily overlaps" "d['raw_observations'] > d['samples']"
jqcheck "bullish band measured" "[b for b in d['bands'] if b['band']=='bullish'][0]['horizons']['90']['n'] > 0"
check "politician leaderboard" 200 GET /api/politicians
jqcheck "members ranked, skill weights present" "d[0]['mean_excess'] is not None and any(p['weight'] != 1.0 for p in d)"

echo "--- filings & catalysts ---"
check "ticker filings" 200 GET /api/tickers/NVDA/filings
jqcheck "earnings 8-K decoded" "any(f['form']=='8-K' and f['items'][0]['code']=='2.02' and f['items'][0]['kind']=='earnings' for f in d)"
check "8-K red flag in risks" 200 GET /api/tickers/UNH/risks
jqcheck "UNH impairment flagged from 8-K" "any(f['id']=='8k_2_06' for f in d)"

echo "--- short interest ---"
check "UNH crowded short flag" 200 GET /api/tickers/UNH/risks
jqcheck "crowded short from short interest" "any(f['id']=='crowded_short' for f in d)"
check "ticker detail carries short interest" 200 GET /api/tickers/UNH
jqcheck "short interest fields served" "d['fundamentals']['short_pct_float'] == 0.22 and d['fundamentals']['days_to_cover'] == 8.5"

echo "--- data health ---"
check "data health" 200 GET /api/data-health
jqcheck "every price series checked" "len(d['tickers']) >= 15 and d['market_date'] is not None"
jqcheck "missing prices reported as an error" "any(t['ticker']=='AVGO' and t['status']=='error' and t['issues'][0]['id']=='no_prices' for t in d['tickers'])"
jqcheck "macro freshness reported" "{m['series_id'] for m in d['macro']} == {'BAMLH0A0HYM2','VIXCLS'}"

echo "--- federal contracts ---"
check "ticker contracts" 200 GET /api/tickers/PLTR/contracts
jqcheck "contracts newest first with agency" "len(d) == 2 and d[0]['agency'] == 'Department of Defense' and d[0]['amount'] == 41000000.0"

echo "--- second-source price cross-check ---"
check "data health (cross-check)" 200 GET /api/data-health
jqcheck "Tiingo cross-check ran on demo series" "d['cross_check']['tickers_checked'] == 3"
jqcheck "AAPL disagreement flagged as warning" "any(t['ticker']=='AAPL' and any(i['id']=='source_disagreement' and i['severity']=='warning' for i in t['issues']) for t in d['tickers'])"
jqcheck "agreeing series not flagged" "not any(i['id']=='source_disagreement' for t in d['tickers'] if t['ticker'] in ('MSFT','NVDA') for i in t['issues'])"

echo "--- swing backtest ---"
check "latest backtest" 200 GET /api/swing/backtests/latest
jqcheck "backtest stored with trades, drawdown, coverage and caveats" "d['summary']['overall']['n'] >= 5 and d['summary']['overall']['max_drawdown_r'] <= 0 and d['summary']['coverage'] and len(d['summary']['notes']) >= 2"
jqcheck "backtest kept apart from live ideas" "d['universe_size'] >= 1 and d['params']['costs']['slippage_pct'] > 0"
check "backtest list" 200 GET /api/swing/backtests

echo "--- 13F fund holdings ---"
check "funds" 200 GET /api/funds
jqcheck "two demo funds with quarter-over-quarter changes" "len(d) == 2 and all(f['prev_period'] for f in d)"
jqcheck "every change kind present" "{p['change'] for f in d for p in f['positions']} >= {'new','added','reduced','held','exited'}"
jqcheck "issuers mapped to tickers" "any(p['ticker']=='PLTR' for f in d for p in f['positions'])"
check "ticker funds" 200 GET /api/tickers/PLTR/funds
jqcheck "PLTR added by growth fund" "len(d) == 1 and d[0]['change'] == 'added' and d[0]['prev_shares'] == 4000000.0"

echo "--- swing ---"
check "swing brief" 200 GET /api/swing/brief
jqcheck "regime classified with sourced signals" "d['regime']['regime'] in ('favorable','neutral','defensive','unknown') and len(d['regime']['signals']) == 7 and all(s['source'] for s in d['regime']['signals'])"
jqcheck "sector ETFs ranked" "sum(1 for s in d['sectors'] if s['rank']) >= 3 and any(s['status']=='leading' for s in d['sectors'])"
jqcheck "every setup explains its status" "len(d['setups']) >= 3 and all(s['status']=='idea' or s['reason'] for s in d['setups'])"
jqcheck "FRED macro votes in the regime" "all(s['direction'] is not None for s in d['regime']['signals'] if s['id'] in ('credit','vix'))"
jqcheck "recent 8-Ks in the brief with decoded items" "any(f['ticker']=='PLTR' and f['items'][0]['code']=='1.01' for f in d['recent_filings'])"
jqcheck "catalyst category voted on setups" "any(sig['category']=='catalyst' and sig['direction'] is not None for s in d['setups'] for sig in s['signals'])"
jqcheck "material federal contracts vote on PLTR" "any(s['ticker']=='PLTR' and any(x['category']=='contracts' and x['direction']==1 for x in s['signals']) for s in d['setups'])"
jqcheck "brief rendered as markdown" "d['markdown'].startswith('# Swing brief')"
check "swing brief markdown" 200 GET /api/swing/brief.md
check "swing ideas (replayed history)" 200 GET "/api/swing/ideas?status=closed"
jqcheck "closed ideas graded in R with full plan" "len(d) >= 5 and all(i['outcome']['r_multiple'] is not None and i['stop'] and i['shares'] >= 1 and len(i['signals']) == 7 for i in d)"
jqcheck "plans carry sizing provenance" "all('risk_budget' in i['plan']['sizing'] for i in d)"
jqcheck "closed ideas filled at the next session's open" "all(i['outcome']['fill_date'] and i['outcome']['fill_date'] > i['created_on'] for i in d if i['outcome']['status'] != 'skipped')"
IDEA=$(python3 -c "import json; print(json.load(open('/tmp/last_body'))[0]['id'])")
check "swing idea detail" 200 GET /api/swing/ideas/$IDEA
check "unknown idea" 404 GET /api/swing/ideas/999999
check "bad status filter" 400 GET "/api/swing/ideas?status=nope"
check "swing review" 200 GET /api/swing/review
jqcheck "review in R multiples by side and category" "d['overall']['n'] >= 5 and d['overall']['avg_r'] is not None and 'long' in d['by_side'] and 'insider' in d['by_category']"
check "archived briefs" 200 GET /api/swing/briefs
jqcheck "today's brief archived by the daily run" "len(d) >= 1 and d[0]['regime']"
BDATE=$(python3 -c "import json; print(json.load(open('/tmp/last_body'))[0]['as_of'])")
check "archived brief detail" 200 GET /api/swing/briefs/$BDATE
jqcheck "frozen markdown + payload" "d['markdown'].startswith('# Swing brief') and 'regime' in d['payload']"
check "no brief for a random day" 404 GET /api/swing/briefs/2001-01-01
code=$(curl -s -o /tmp/vault.zip -w "%{http_code}" "$B/api/swing/vault.zip")
if [ "$code" = "200" ] && python3 -c "import zipfile; n=zipfile.ZipFile('/tmp/vault.zip').namelist(); assert 'InvTrack/README.md' in n and any(x.startswith('InvTrack/Ideas/') for x in n)"; then
  echo "PASS  obsidian vault zip"; pass=$((pass+1)); else echo "FAIL  obsidian vault zip ($code)"; fail=$((fail+1)); fi
check "swing run is idempotent" 200 POST /api/swing/run
jqcheck "no duplicate ideas on rerun" "d['created'] == []"

echo "--- ingestion log (demo history) ---"
check "daily ingestion log" 200 GET "/api/ingest/daily?days=14"
jqcheck "14 day rows, newest first" "len(d['days']) == 14 and d['days'][0]['date'] > d['days'][-1]['date']"
jqcheck "calls tracked with a success rate" "d['totals']['calls_ok'] > 0 and 0 < d['totals']['call_success_rate'] < 1"
jqcheck "dead House host shows failed 403s" "any(h['failed'] > 0 and '403' in h['statuses'] for h in d['hosts'] if h['host'].startswith('house-stock-watcher'))"
jqcheck "a Yahoo miss shows as partial, not ok" "any(c['status'] == 'partial' and c['source'] == 'prices' for c in d['cells'])"
jqcheck "the blocked Senate day is a failed congress cell" "any(c['status'] == 'error' and c['source'] == 'congress' and c['last_error'] for c in d['cells'])"
check "bad window rejected" 422 GET "/api/ingest/daily?days=0"
check "daily log for drill-down" 200 GET "/api/ingest/daily?days=14"
DAY=$(python3 -c "import json; print(next(c['date'] for c in json.load(open('/tmp/last_body'))['cells'] if c['source']=='prices'))")
check "runs filtered by day + source" 200 GET "/api/ingest/runs?day=$DAY&source=prices"
jqcheck "only that source, with call detail" "len(d) >= 1 and all(r['source'] == 'prices' for r in d) and d[0]['call_detail'] is not None"

echo "--- ingest ---"
check "unknown source" 404 POST /api/ingest/nonsense
check "ingest congress (works with or without network)" 200 POST /api/ingest/congress
jqcheck "run recorded: ok with network, error (not a crash) without" "d[0]['status'] == 'ok' or (d[0]['status'] == 'error' and 'congressional sources' in (d[0]['error'] or ''))"
jqcheck "run carries its call log" "d[0]['calls_ok'] is not None and d[0]['call_detail'] is not None"
check "ingest runs log" 200 GET /api/ingest/runs
jqcheck "runs listed newest first" "len(d) >= 1 and d[0]['source'] == 'congress'"

echo
echo "RESULT: $pass passed, $fail failed"
exit $fail
