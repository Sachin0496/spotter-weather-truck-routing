"""Optional fixed addresses for upstream hosts (`UPSTREAM_HOST_OVERRIDES`).

Open-Meteo answers from the server nearest to the caller. From some cloud
hosts (Render's Oregon region, for one) its nearest server accepts the
connection and then never replies, so every forecast request stalls. Pinning
the host to another of its servers works around that:

    UPSTREAM_HOST_OVERRIDES="api.open-meteo.com=188.40.99.226"

Only the address changes. TLS still uses and verifies the real host name.
"""

from __future__ import annotations

import os

from urllib3.util import connection as urllib3_connection


def parse(value: str) -> dict[str, str]:
    out = {}
    for item in value.split(","):
        host, sep, ip = item.partition("=")
        if sep and host.strip() and ip.strip():
            out[host.strip().lower()] = ip.strip()
    return out


OVERRIDES = parse(os.environ.get("UPSTREAM_HOST_OVERRIDES", ""))


def resolve(host: str) -> str:
    return OVERRIDES.get(host.lower(), host)


_original_create_connection = urllib3_connection.create_connection


def _create_connection(address, *args, **kwargs):
    host, port = address
    return _original_create_connection((resolve(host), port), *args, **kwargs)


def install() -> None:
    """Route urllib3 (and so `requests`) connections through `resolve`."""
    urllib3_connection.create_connection = _create_connection
