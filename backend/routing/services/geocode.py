"""Place search via Photon (OpenStreetMap data, free, no key)."""

from __future__ import annotations

import hashlib
import re

from django.conf import settings
from django.core.cache import cache

from .upstream import UpstreamError, get_json

LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def parse_latlon(text: str) -> dict | None:
    """'41.88, -87.63' -> a place dict, or None if `text` isn't a coordinate pair."""
    m = LATLON.match(text)
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"label": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}


def _label(props: dict) -> str:
    parts = [props.get("name")]
    if props.get("housenumber") and props.get("street"):
        parts = [f"{props['housenumber']} {props['street']}"]
    for key in ("city", "state"):
        value = props.get(key)
        if value and value not in parts:
            parts.append(value)
    if props.get("countrycode") and props["countrycode"].upper() != "US":
        parts.append(props.get("country"))
    return ", ".join(p for p in parts if p)


def search(query: str, limit: int = 6) -> list[dict]:
    query = query.strip()
    if not query:
        return []
    direct = parse_latlon(query)
    if direct:
        return [direct]
    key = "geo:" + hashlib.sha1(f"{query.lower()}|{limit}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    params = {"q": query, "limit": limit, "lang": "en", "lat": 39.5, "lon": -98.35}
    data = get_json(settings.PHOTON_URL, params, service="Place search (Photon)")
    if not isinstance(data, dict):
        raise UpstreamError("Place search returned an unexpected response.")
    out, seen = [], set()
    for feature in data.get("features") or []:
        lon, lat = feature["geometry"]["coordinates"]
        label = _label(feature.get("properties") or {})
        if not label or label in seen:
            continue
        seen.add(label)
        out.append({"label": label, "lat": float(lat), "lon": float(lon)})
    cache.set(key, out, 24 * 3600)
    return out


def resolve(place: str | dict) -> dict:
    """A place given as text or {lat, lon[, label]} -> {label, lat, lon}."""
    if isinstance(place, dict):
        lat, lon = float(place["lat"]), float(place["lon"])
        return {"label": place.get("label") or f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}
    hits = search(place, limit=1)
    if not hits:
        raise UpstreamError(f'Could not find a place called "{place}".', status=422)
    return hits[0]
