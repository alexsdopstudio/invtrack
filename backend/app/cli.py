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
    args = parser.parse_args()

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
        elif args.command == "export-vault":
            from .vault import write_vault

            print(f"wrote {write_vault(db, args.dir)} notes to {args.dir}")


if __name__ == "__main__":
    main()
