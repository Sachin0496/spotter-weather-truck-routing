"""Shared HTTP session and the error type for failures of third-party services."""

from __future__ import annotations

import logging
import time

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util import connection as urllib3_connection
from urllib3.util.retry import Retry

# Resolve and connect over IPv4 only. Some hosts (Render, for one) have no IPv6
# route, and there an AAAA lookup for api.open-meteo.com hangs for minutes,
# which stalls every forecast request. Every provider used here has IPv4.
urllib3_connection.HAS_IPV6 = False

log = logging.getLogger(__name__)


class UpstreamError(Exception):
    """A routing, weather, or geocoding provider failed or returned nothing usable."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        retry = Retry(
            total=2,
            backoff_factor=0.5,
            status_forcelist=(500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
        )
        adapter = HTTPAdapter(max_retries=retry, pool_maxsize=16)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers["User-Agent"] = settings.HTTP_USER_AGENT
        _session = s
    return _session


def get_json(url: str, params: dict | None = None, *, service: str, timeout: float | None = None) -> object:
    started = time.monotonic()
    try:
        resp = session().get(url, params=params, timeout=timeout or settings.UPSTREAM_TIMEOUT_SECONDS)
    except requests.Timeout as exc:
        log.warning("%s timed out after %.1fs", service, time.monotonic() - started)
        raise UpstreamError(f"{service} is not responding right now; please try again.", status=504) from exc
    except requests.RequestException as exc:
        log.warning("%s failed after %.1fs: %s", service, time.monotonic() - started, exc.__class__.__name__)
        raise UpstreamError(f"{service} is unreachable ({exc.__class__.__name__}).") from exc
    log.info("%s: HTTP %s in %.1fs", service, resp.status_code, time.monotonic() - started)
    if resp.status_code == 429:
        raise UpstreamError(f"{service} rate limit reached; please try again in a minute.", status=503)
    if resp.status_code >= 500:
        raise UpstreamError(f"{service} returned HTTP {resp.status_code}.")
    try:
        return resp.json()
    except ValueError as exc:
        raise UpstreamError(f"{service} returned an invalid response.") from exc
