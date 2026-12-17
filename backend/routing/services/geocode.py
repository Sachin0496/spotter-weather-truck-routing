"""Place search: Photon (OpenStreetMap data, free, no key), with Open-Meteo's
geocoder as a fallback. Photon refuses connections from some cloud hosts
(Render, for one), so the fallback keeps search working wherever the app runs."""

from __future__ import annotations

import hashlib
import logging
import re

from django.conf import settings
from django.core.cache import cache

from .upstream import UpstreamError, get_json

log = logging.getLogger(__name__)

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
    try:
        out = _photon(query, limit)
    except UpstreamError as exc:
        log.warning("Photon failed (%s); falling back to Open-Meteo geocoding", exc)
        try:
            out = _open_meteo(query, limit)
        except UpstreamError:
            raise exc from None
    cache.set(key, out, 24 * 3600)
    return out


def _photon(query: str, limit: int) -> list[dict]:
    params = {"q": query, "limit": limit, "lang": "en", "lat": 39.5, "lon": -98.35}
    data = get_json(settings.PHOTON_URL, params, service="Place search (Photon)", timeout=8)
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
    return out


def _open_meteo(query: str, limit: int) -> list[dict]:
    """Open-Meteo's geocoder matches a place *name* only, so "Denver, CO" is
    searched as "Denver" and the rest ("CO", "Colorado") ranks the matches."""
    name, _, rest = query.partition(",")
    hint = rest.strip().lower()
    hint = US_STATES.get(hint.upper(), hint).lower()
    params = {"name": name.strip(), "count": 20, "language": "en", "format": "json"}
    data = get_json(settings.OPEN_METEO_GEOCODE_URL, params, service="Place search (Open-Meteo)", timeout=10)
    if not isinstance(data, dict):
        raise UpstreamError("Place search returned an unexpected response.")
    results = data.get("results") or []

    def rank(r: dict) -> tuple:
        admin = (r.get("admin1") or "").lower()
        country = (r.get("country") or "").lower()
        hinted = bool(hint) and hint in (admin, country, (r.get("country_code") or "").lower())
        return (not hinted, r.get("country_code") != "US", -(r.get("population") or 0))

    out, seen = [], set()
    for r in sorted(results, key=rank):
        parts = [r.get("name"), r.get("admin1")]
        if r.get("country_code") != "US":
            parts.append(r.get("country"))
        label = ", ".join(p for p in parts if p)
        if not label or label in seen:
            continue
        seen.add(label)
        out.append({"label": label, "lat": float(r["latitude"]), "lon": float(r["longitude"])})
        if len(out) >= limit:
            break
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


US_STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
