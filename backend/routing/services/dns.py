"""Name resolution that cannot hang.

`socket.getaddrinfo` has no timeout. On some hosts (Render, for one) looking up
api.open-meteo.com never returns, and every forecast request stalls with it.
Here each lookup gets a deadline; a host whose system lookup misses it is
resolved over DNS-over-HTTPS (Cloudflare, then Google, both reached by IP)
from then on. Answers are cached, and connections still use the real host name
for TLS, so certificates are verified as usual.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from urllib3.util import connection as urllib3_connection

log = logging.getLogger(__name__)

SYSTEM_TIMEOUT_S = 4.0
CACHE_TTL_S = 600.0
DOH_SERVERS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")

_lock = threading.Lock()
_cache: dict[str, tuple[str, float]] = {}  # host -> (ipv4, expires at)
_use_doh: set[str] = set()  # hosts whose system lookup hung once
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="dns")


def _system_lookup(host: str) -> str:
    infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    return infos[0][4][0]


def _doh_lookup(host: str) -> str:
    errors = []
    for server in DOH_SERVERS:
        url = f"{server}?name={host}&type=A"
        req = urllib.request.Request(url, headers={"accept": "application/dns-json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                answers = json.load(resp).get("Answer") or []
        except (OSError, ValueError) as exc:
            errors.append(f"{server}: {exc.__class__.__name__}")
            continue
        for answer in answers:
            if answer.get("type") == 1:  # A record
                return answer["data"]
        errors.append(f"{server}: no A record")
    raise OSError(f"Could not resolve {host} ({'; '.join(errors)})")


def resolve(host: str) -> str:
    """IPv4 address for `host`, within a few seconds or an OSError."""
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    now = time.monotonic()
    with _lock:
        hit = _cache.get(host)
        if hit and hit[1] > now:
            return hit[0]
        doh = host in _use_doh
    if not doh:
        try:
            ip = _pool.submit(_system_lookup, host).result(timeout=SYSTEM_TIMEOUT_S)
        except FutureTimeout:
            log.warning("System DNS lookup for %s hung; using DNS-over-HTTPS for it", host)
            with _lock:
                _use_doh.add(host)
            ip = _doh_lookup(host)
    else:
        ip = _doh_lookup(host)
    with _lock:
        _cache[host] = (ip, now + CACHE_TTL_S)
    return ip


_original_create_connection = urllib3_connection.create_connection


def _create_connection(address, *args, **kwargs):
    host, port = address
    return _original_create_connection((resolve(host), port), *args, **kwargs)


def install() -> None:
    """Route urllib3 (and so `requests`) connections through `resolve`."""
    urllib3_connection.create_connection = _create_connection
