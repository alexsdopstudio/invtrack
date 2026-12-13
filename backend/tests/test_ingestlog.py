from datetime import date, datetime, timedelta, timezone

import httpx

from app.ingestion import calls
from app.ingestion.runner import run_job
from app.ingestlog import cell_status, daily
from app.models import IngestionRun


def test_counting_transport_records_ok_and_failed():
    def handler(request):
        if request.url.path == "/bad":
            return httpx.Response(403)
        if request.url.path == "/boom":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, text="ok")

    log = calls.start()
    try:
        with calls.CountingClient(transport=httpx.MockTransport(handler)) as c:
            c.get("https://a.example/ok")
            c.get("https://a.example/bad")
            try:
                c.get("https://b.example/boom")
            except httpx.ConnectError:
                pass
    finally:
        calls.stop()
    d = log.detail()
    assert d["a.example"]["ok"] == 1 and d["a.example"]["failed"] == 1
    assert d["a.example"]["statuses"] == {"200": 1, "403": 1}
    assert d["a.example"]["errors"] == ["/bad: HTTP 403"]
    assert d["b.example"]["statuses"] == {"error": 1}
    assert "ConnectError" in d["b.example"]["errors"][0]


def test_record_outside_a_job_is_a_noop():
    calls.record("yfinance", False, error="x")  # must not raise


def test_run_job_stores_calls_even_when_the_job_fails(db):
    def job(_db):
        calls.record("yfinance", True, target="AAA")
        calls.record("yfinance", False, error="no bars returned", target="BBB")
        return 1

    def broken(_db):
        calls.record("data.sec.gov", False, 503, "HTTP 503", "/x")
        raise RuntimeError("source down")

    ok = run_job(db, "prices", job)
    bad = run_job(db, "filings", broken)
    assert (ok.status, ok.calls_ok, ok.calls_failed) == ("ok", 1, 1)
    assert ok.call_detail["yfinance"]["errors"] == ["BBB: no bars returned"]
    assert ok.call_detail["yfinance"]["statuses"] == {"ok": 1, "no data": 1}
    assert (bad.status, bad.calls_failed) == ("error", 1)


def test_cell_status():
    assert cell_status(2, 0, 0, 0) == "ok"
    assert cell_status(1, 0, 0, 3) == "partial"
    assert cell_status(1, 1, 0, 0) == "mixed"
    assert cell_status(0, 2, 0, 0) == "error"
    assert cell_status(0, 0, 1, 0) == "running"


def test_daily_groups_by_day_and_source(db):
    today = datetime.now(timezone.utc).replace(hour=7, minute=0, second=0, microsecond=0)
    yday = today - timedelta(days=1)
    det = {"yfinance": {"ok": 8, "failed": 2, "statuses": {"ok": 8, "no data": 2},
                        "errors": ["AAA: no bars returned"]}}
    db.add_all([
        IngestionRun(source="prices", status="ok", rows_upserted=10, started_at=today,
                     calls_ok=8, calls_failed=2, call_detail=det),
        IngestionRun(source="congress", status="error", error="all congressional sources failed\nTraceback",
                     started_at=today, calls_ok=0, calls_failed=2, call_detail={}),
        IngestionRun(source="prices", status="ok", rows_upserted=5, started_at=yday,
                     calls_ok=10, calls_failed=0, call_detail={"yfinance": {"ok": 10, "failed": 0,
                                                                            "statuses": {"ok": 10}, "errors": []}}),
        IngestionRun(source="macro", status="ok", rows_upserted=1, started_at=yday),  # pre-tracking
        IngestionRun(source="macro", status="ok", started_at=today - timedelta(days=40)),  # outside window
    ])
    db.commit()
    out = daily(db, days=7, today=today.date())
    assert out["days"][0]["date"] == today.date()
    assert out["days"][0]["sources_failing"] == ["congress"]
    assert (out["days"][0]["calls_ok"], out["days"][0]["calls_failed"]) == (8, 4)
    cells = {(c["date"], c["source"]): c for c in out["cells"]}
    assert cells[(today.date(), "prices")]["status"] == "partial"
    assert cells[(today.date(), "congress")]["status"] == "error"
    assert cells[(today.date(), "congress")]["last_error"] == "all congressional sources failed"
    assert cells[(yday.date(), "prices")]["status"] == "ok"
    assert cells[(yday.date(), "macro")]["tracked"] is False
    assert out["totals"]["runs"] == 4
    assert out["hosts"][0]["host"] == "yfinance" and out["hosts"][0]["failed"] == 2
    assert len(out["days"]) == 7 and out["days"][-1]["runs"] == 0
    assert isinstance(out["start"], date)
