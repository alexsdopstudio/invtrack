"""Shared HTTP helpers for ingestion. SEC etiquette: identify with a
descriptive User-Agent and keep the request rate well under their 10 req/s
guidance."""

import time

import httpx

from ..config import get_settings
from .calls import CountingClient

MIN_INTERVAL_SECONDS = 0.5
_last_request = 0.0


def client() -> httpx.Client:
    return CountingClient(
        timeout=30.0,
        follow_redirects=True,
        headers={"User-Agent": get_settings().sec_edgar_user_agent},
    )


# efdsearch.senate.gov answers 403 to non-browser User-Agents (the email UA the
# SEC asks for gets blocked), so senate scraping uses a browser-like client
# with the headers a real browser sends. The SEC keeps getting the email UA.
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def browser_client() -> httpx.Client:
    return CountingClient(
        timeout=30.0,
        follow_redirects=True,
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )


def throttle() -> None:
    """Global polite throttle for government sites (sec.gov asks <=10 req/s;
    we stay far below for every source)."""
    global _last_request
    wait = MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()


def sec_get(http: httpx.Client, url: str) -> httpx.Response:
    """GET against sec.gov/data.sec.gov with polite throttling."""
    throttle()
    resp = http.get(url)
    resp.raise_for_status()
    return resp
