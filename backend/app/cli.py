"""Command-line entry points:

    python -m app.cli init-db          # create tables (quick start; Alembic for Supabase)
    python -m app.cli ingest all       # or one of: tickers congress insider insider_scan fundamentals prices
    python -m app.cli score            # recompute composite scores
    python -m app.cli seed-demo        # load synthetic demo data (no network needed)
    python -m app.cli backfill-10b51   # re-fetch old Form 4s to fill the 10b5-1 plan flag (network)
    python -m app.cli swing            # grade open swing ideas + generate today's, print the brief
    python -m app.cli swing-replay --days 180   # point-in-time replay of past sessions
    python -m app.cli export-vault --dir ../vault   # Obsidian vault: briefs, ideas, ticker hubs
    python -m app.cli backtest --years 5        # swing rules replayed in memory; saved to backtest_run
    python -m app.cli export-data --dir ../data [--duckdb ../data/invtrack.duckdb]  # DB -> Parquet files
    python -m app.cli import-data --dir ../data [--replace]   # Parquet files -> DATABASE_URL
    python -m app.cli restore-data --dir ../data   # fresh local SQLite <- data/ (skips if it has rows)
    python -m app.cli validate-score --years 4 --horizon 21   # does each score factor predict excess returns?
"""

import argparse
import logging

from .db import Base, SessionLocal, engine as db_engine
from .ingestion.runner import ALL_SOURCES, run_sources
from .scoring import engine as scoring_engine

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def main() -> None:
    parser = argparse.ArgumentParser(prog="invtrack")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")
    ingest = sub.add_parser("ingest")
    ingest.add_argument("source", choices=[*ALL_SOURCES, "all"])
    sub.add_parser("score")
    sub.add_parser("seed-demo")
    sub.add_parser("backfill-10b51")
    sub.add_parser("swing")
    replay = sub.add_parser("swing-replay")
    replay.add_argument("--days", type=int, default=180)
    bt = sub.add_parser("backtest")
    bt.add_argument("--years", type=int, default=5)
    bt.add_argument("--tickers", nargs="*", help="explicit universe (default: UNIVERSE_FILE, else targets)")
    vault = sub.add_parser("export-vault")
    vault.add_argument("--dir", default="../vault")
    exp = sub.add_parser("export-data")
    exp.add_argument("--dir", default="../data")
    exp.add_argument("--duckdb", help="also build a DuckDB file from the export (e.g. ../data/invtrack.duckdb)")
    imp = sub.add_parser("import-data")
    imp.add_argument("--dir", default="../data")
    imp.add_argument("--replace", action="store_true", help="empty every table first")
    val = sub.add_parser("validate-score")
    val.add_argument("--years", type=int, default=4)
    val.add_argument("--horizon", type=int, default=21, help="forward window in trading days")
    val.add_argument("--tickers", nargs="*", help="explicit universe (default: UNIVERSE_FILE, else targets)")
    rst = sub.add_parser("restore-data")
    rst.add_argument("--dir", default="../data")
    args = parser.parse_args()

    if args.command == "restore-data":
        from pathlib import Path

        from .config import get_settings
        from .datafiles import restore_sqlite

        ini = Path(__file__).resolve().parent.parent / "alembic.ini"
        print(restore_sqlite(get_settings().database_url, args.dir, ini))
        return

    if args.command == "export-data":
        from .datafiles import build_duckdb, export_files

        manifest = export_files(db_engine, args.dir)
        total = sum(manifest["tables"].values())
        print(f"exported {total} rows from {len(manifest['tables'])} tables to {args.dir}")
        for name, n in manifest["tables"].items():
            if n:
                print(f"  {name}: {n}")
        if args.duckdb:
            print(f"duckdb: {build_duckdb(args.dir, args.duckdb)} tables in {args.duckdb}")
        return
    if args.command == "import-data":
        from .datafiles import import_files

        counts = import_files(db_engine, args.dir, replace=args.replace)
        print(f"imported {sum(counts.values())} rows into {len(counts)} tables")
        return

    if args.command == "init-db":
        Base.metadata.create_all(db_engine)
        print("tables created")
        return

    with SessionLocal() as db:
        if args.command == "ingest":
            sources = ALL_SOURCES if args.source == "all" else [args.source]
            for run in run_sources(db, sources):
                print(f"{run.source}: {run.status} ({run.rows_upserted} rows)"
                      + (f" — {run.error.splitlines()[0]}" if run.error else ""))
            stored = scoring_engine.compute_and_store(db)
            print(f"recomputed {len(stored)} scores")
            from .alerts import detect_alerts

            print(f"{len(detect_alerts(db))} new alerts")
            from .swing import service as swing

            result = swing.run_daily_safe(db)
            if result:
                print(f"swing: {result['regime']} regime, {len(result['created'])} new ideas, "
                      f"{len(result['closed'])} closed")
        elif args.command == "score":
            for score in scoring_engine.compute_and_store(db):
                print(f"{score.ticker}: {score.total}")
        elif args.command == "seed-demo":
            from .demo import seed_demo

            Base.metadata.create_all(db_engine)
            for source, count in seed_demo(db).items():
                print(f"{source}: {count} rows")
        elif args.command == "backfill-10b51":
            from .backfill import backfill_10b51

            updated, failed = backfill_10b51(db)
            print(f"updated {updated} trades ({failed} filings failed)")
        elif args.command == "swing":
            from .swing import service as swing

            swing.run_daily(db)
            print(swing.brief(db)["markdown"])
        elif args.command == "swing-replay":
            from datetime import date, timedelta

            from .swing import service as swing

            n = swing.replay(db, date.today() - timedelta(days=args.days), date.today())
            print(f"replayed {n} sessions")
        elif args.command == "backtest":
            from .swing import backtest

            start, end = backtest.default_window(args.years)
            out = backtest.run(db, start, end, args.tickers or None)
            o = out["summary"]["overall"]
            print(f"backtest #{out['id']}: {out['sessions']} sessions, {out['universe_size']} tickers "
                  f"({out['universe_source']}) -> {o['n']} trades, win {o['hit_rate']}, "
                  f"expectancy {o['avg_r']}R, max drawdown {o['max_drawdown_r']}R")
            for n in out["summary"]["notes"]:
                print(" -", n)
        elif args.command == "validate-score":
            from datetime import date, timedelta

            from .swing.backtest import universe
            from .validation import validate

            names, source = universe(db, args.tickers or None)
            out = validate(db, names, date.today() - timedelta(days=365 * args.years), date.today(),
                           args.horizon)
            print(f"{out['universe_size']} tickers ({source}), {out['rebalance_dates']} dates, "
                  f"{args.horizon}-session forward excess vs {out['benchmark']}; "
                  f"XBRL filings for {out['xbrl_coverage']['tickers_with_filings']} tickers")
            for name, f in out["factors"].items():
                print(f"  {name} (n {f['observations']}): IC {f['mean_ic']} (t {f['ic_t']}), Q5-Q1 {f['q5_minus_q1']} "
                      f"(t {f['spread_t']}), quintiles {f['quintile_excess']}")
                for band, b in (f.get("bands") or {}).items():
                    print(f"      {band}: n {b['n']}, mean excess {b['mean_excess']}")
            for k, why in out["untestable"].items():
                print(f"  {k}: not testable — {why}")
        elif args.command == "export-vault":
            from .vault import write_vault

            print(f"wrote {write_vault(db, args.dir)} notes to {args.dir}")


if __name__ == "__main__":
    main()
