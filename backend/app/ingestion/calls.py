"""Per-run call log: every outbound data call made while an ingestion job
runs is counted here (per host: ok / failed, HTTP status codes, a few sample
errors), so the ingestion dashboard can show day by day which calls worked
and which did not — including per-ticker failures that a job swallows to
keep going (a run can be "ok" while 3 of 200 tickers failed).

httpx clients built by ingestion.http count automatically (CountingClient); library calls without an httpx client (yfinance) report
themselves with record()."""

from __future__ import annotations

from collections import Counter
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

import httpx

MAX_SAMPLE_ERRORS = 5


class CallLog:
    def __init__(self) -> None:
        self.hosts: dict[str, dict[str, Any]] = {}

    def record(self, host: str, ok: bool, status: int | None = None,
               error: str | None = None, target: str | None = None) -> None:
        h = self.hosts.setdefault(host, {"ok": 0, "failed": 0, "statuses": Counter(), "errors": []})
        h["ok" if ok else "failed"] += 1
        h["statuses"][_status_key(ok, status, error)] += 1
        if not ok and len(h["errors"]) < MAX_SAMPLE_ERRORS:
            msg = (error or f"HTTP {status}").strip().splitlines()[0][:300]
            h["errors"].append(f"{target}: {msg}" if target else msg)

    @property
    def ok(self) -> int:
        return sum(h["ok"] for h in self.hosts.values())

    @property
    def failed(self) -> int:
        return sum(h["failed"] for h in self.hosts.values())

    def detail(self) -> dict[str, Any]:
        return {
            host: {"ok": h["ok"], "failed": h["failed"],
                   "statuses": dict(h["statuses"]), "errors": list(h["errors"])}
            for host, h in sorted(self.hosts.items())
        }


NO_DATA_ERRORS = ("no bars returned", "empty info")


def _status_key(ok: bool, status: int | None, error: str | None) -> str:
    """HTTP code when there is one; otherwise ok / no data (empty answer,
    typical of Yahoo throttling) / error (exception: timeout, refused, ...)."""
    if status is not None:
        return str(status)
    if ok:
        return "ok"
    return "no data" if error in NO_DATA_ERRORS else "error"


_current: ContextVar[CallLog | None] = ContextVar("ingestion_call_log", default=None)


def start() -> CallLog:
    log = CallLog()
    _current.set(log)
    return log


def stop() -> None:
    _current.set(None)


def record(host: str, ok: bool, status: int | None = None,
           error: str | None = None, target: str | None = None) -> None:
    """Count one call against the job currently running (no-op outside a job)."""
    log = _current.get()
    if log is not None:
        log.record(host, ok, status, error, target)


def _short_path(url: httpx.URL) -> str:
    path = url.path
    return path if len(path) <= 80 else path[:77] + "..."


class CountingClient(httpx.Client):
    """httpx.Client that counts every request it sends: a final status >= 400
    or an exception (timeout, DNS, refused connection, proxy block) is a
    failed call. Subclassing send() rather than swapping the transport keeps
    httpx's normal environment handling (HTTPS_PROXY, CA bundle) intact —
    a custom transport silently drops env proxies."""

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        try:
            resp = super().send(request, **kwargs)
        except Exception as exc:
            record(request.url.host, False, None, f"{type(exc).__name__}: {exc}",
                   _short_path(request.url))
            raise
        ok = resp.status_code < 400
        record(request.url.host, ok, resp.status_code, None if ok else f"HTTP {resp.status_code}",
               None if ok else _short_path(request.url))
        return resp


def host_of(url: str) -> str:
    return urlsplit(url).hostname or url
