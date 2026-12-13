"""Ingestion log read model: per day (UTC) and per source, how many runs
worked, how many outbound data calls succeeded or failed, on which hosts,
with which HTTP status codes and sample errors. Built from ingestion_run
(runner.run_job + ingestion.calls)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import IngestionRun


def _day(ts: datetime) -> date:
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc)
    return ts.date()


def _merge_hosts(into: dict[str, dict[str, Any]], detail: dict[str, Any] | None) -> None:
    for host, h in (detail or {}).items():
        m = into.setdefault(host, {"ok": 0, "failed": 0, "statuses": Counter(), "errors": []})
        m["ok"] += h.get("ok", 0)
        m["failed"] += h.get("failed", 0)
        m["statuses"].update(h.get("statuses") or {})
        for e in h.get("errors") or []:
            if len(m["errors"]) < 5 and e not in m["errors"]:
                m["errors"].append(e)


def _hosts_out(hosts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"host": host, "ok": h["ok"], "failed": h["failed"],
         "statuses": dict(h["statuses"]), "errors": h["errors"]}
        for host, h in sorted(hosts.items(), key=lambda kv: (-kv[1]["failed"], kv[0]))
    ]


def cell_status(ok_runs: int, error_runs: int, running: int, calls_failed: int) -> str:
    """ok = every run ok and no failed call; partial = runs ok but some calls
    failed (e.g. a few tickers); mixed = some runs failed; error = all failed."""
    if ok_runs + error_runs == 0:
        return "running" if running else "none"
    if error_runs and not ok_runs:
        return "error"
    if error_runs:
        return "mixed"
    return "partial" if calls_failed else "ok"


def daily(db: Session, days: int = 30, today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    start = today - timedelta(days=days - 1)
    since = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    runs = db.scalars(
        select(IngestionRun).where(IngestionRun.started_at >= since)
        .order_by(IngestionRun.started_at)
    ).all()

    cells: dict[tuple[date, str], dict[str, Any]] = {}
    window_hosts: dict[str, dict[str, Any]] = {}
    for r in runs:
        d = _day(r.started_at)
        if d < start:
            continue
        c = cells.setdefault((d, r.source), {
            "runs": 0, "ok_runs": 0, "error_runs": 0, "running": 0, "rows": 0,
            "calls_ok": 0, "calls_failed": 0, "tracked": False, "last_error": None,
            "hosts": {}, "last_run_id": None,
        })
        c["runs"] += 1
        c["last_run_id"] = r.id
        if r.status == "ok":
            c["ok_runs"] += 1
        elif r.status == "error":
            c["error_runs"] += 1
            c["last_error"] = (r.error or "").strip().splitlines()[0][:400] if r.error else None
        else:
            c["running"] += 1
        c["rows"] += r.rows_upserted or 0
        if r.calls_ok is not None:
            c["tracked"] = True
            c["calls_ok"] += r.calls_ok
            c["calls_failed"] += r.calls_failed or 0
            _merge_hosts(c["hosts"], r.call_detail)
            _merge_hosts(window_hosts, r.call_detail)

    sources = sorted({s for _, s in cells})
    day_rows = []
    for i in range(days):
        d = today - timedelta(days=i)
        day_cells = [(s, cells[(d, s)]) for s in sources if (d, s) in cells]
        day_rows.append({
            "date": d,
            "runs": sum(c["runs"] for _, c in day_cells),
            "ok_runs": sum(c["ok_runs"] for _, c in day_cells),
            "error_runs": sum(c["error_runs"] for _, c in day_cells),
            "rows": sum(c["rows"] for _, c in day_cells),
            "calls_ok": sum(c["calls_ok"] for _, c in day_cells),
            "calls_failed": sum(c["calls_failed"] for _, c in day_cells),
            "sources_failing": sorted(
                s for s, c in day_cells
                if cell_status(c["ok_runs"], c["error_runs"], c["running"], c["calls_failed"])
                in ("error", "mixed")
            ),
        })

    cell_rows = [
        {
            "date": d, "source": s,
            "status": cell_status(c["ok_runs"], c["error_runs"], c["running"], c["calls_failed"]),
            "runs": c["runs"], "ok_runs": c["ok_runs"], "error_runs": c["error_runs"],
            "rows": c["rows"], "calls_ok": c["calls_ok"], "calls_failed": c["calls_failed"],
            "tracked": c["tracked"], "last_error": c["last_error"],
            "last_run_id": c["last_run_id"], "hosts": _hosts_out(c["hosts"]),
        }
        for (d, s), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1]), reverse=True)
    ]
    total_ok = sum(r["calls_ok"] for r in day_rows)
    total_failed = sum(r["calls_failed"] for r in day_rows)
    return {
        "start": start, "end": today, "days_requested": days,
        "sources": sources,
        "totals": {
            "runs": sum(r["runs"] for r in day_rows),
            "ok_runs": sum(r["ok_runs"] for r in day_rows),
            "error_runs": sum(r["error_runs"] for r in day_rows),
            "calls_ok": total_ok, "calls_failed": total_failed,
            "call_success_rate": round(total_ok / (total_ok + total_failed), 4)
            if total_ok + total_failed else None,
        },
        "days": day_rows,
        "cells": cell_rows,
        "hosts": _hosts_out(window_hosts),
    }
