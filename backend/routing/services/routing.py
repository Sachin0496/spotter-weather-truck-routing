"""Route options from OSRM, always aiming for three distinct routes.

OSRM's `alternatives=3` often returns only one or two routes (it only offers
alternatives that pass its own quality checks). When that happens we ask for
extra routes forced through a via point to either side of the straight line
between origin and destination, and keep the ones that are genuinely
different (low overlap with the routes we already have) and not absurd
detours.
"""

from __future__ import annotations

import hashlib
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache

from . import geo
from .upstream import UpstreamError, get_json

log = logging.getLogger(__name__)

MI_PER_M = 1 / 1609.344
# The public OSRM demo server is shared and its latency swings from ~2 s to
# ~50 s on long trips, so the main request gets a generous timeout while the
# optional via-point alternatives give up sooner.
MAIN_TIMEOUT_S = 60.0
VIA_TIMEOUT_S = 25.0
# OSRM's public server only has a car profile. Trucks are slower on fast roads,
# so no segment is allowed to be faster than this speed.
TRUCK_MAX_MPH = 65.0


@dataclass
class Route:
    coords: list[geo.Coord]  # (lon, lat)
    cum_mi: list[float]  # distance at each vertex
    cum_drive_s: list[float]  # truck driving time at each vertex
    source: str  # "osrm" or "via"
    summary: str = ""
    via: geo.Coord | None = field(default=None)

    @property
    def distance_mi(self) -> float:
        return self.cum_mi[-1]

    @property
    def drive_s(self) -> float:
        return self.cum_drive_s[-1]


def _build_route(raw: dict, source: str, via: geo.Coord | None = None) -> Route | None:
    coords = [(float(lon), float(lat)) for lon, lat in raw["geometry"]["coordinates"]]
    if len(coords) < 2:
        return None
    cum_mi = geo.cumulative_miles(coords)
    # Per-segment durations from the annotations (one entry per vertex pair).
    seg_dur: list[float] = []
    for leg in raw.get("legs", []):
        seg_dur.extend((leg.get("annotation") or {}).get("duration") or [])
    if len(seg_dur) != len(coords) - 1:
        # Shouldn't happen, but fall back to spreading the total evenly by distance.
        total = float(raw.get("duration") or 0.0)
        dist = cum_mi[-1] or 1.0
        seg_dur = [total * (cum_mi[i + 1] - cum_mi[i]) / dist for i in range(len(coords) - 1)]
    cum_s = [0.0]
    for i, d in enumerate(seg_dur):
        seg_mi = cum_mi[i + 1] - cum_mi[i]
        cum_s.append(cum_s[-1] + max(float(d), seg_mi / TRUCK_MAX_MPH * 3600))
    names = [leg.get("summary", "") for leg in raw.get("legs", []) if leg.get("summary")]
    return Route(coords, cum_mi, cum_s, source, summary=", ".join(names), via=via)


def _osrm(points: list[geo.Coord], alternatives: bool, timeout: float = MAIN_TIMEOUT_S) -> list[dict]:
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points)
    key = "osrm:" + hashlib.sha1(f"{path}|{alternatives}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    params = {
        "overview": "full",
        "geometries": "geojson",
        "annotations": "duration",
        "steps": "false",
        "alternatives": "3" if alternatives else "false",
    }
    data = get_json(
        f"{settings.OSRM_BASE_URL}/route/v1/driving/{path}",
        params,
        service="Routing service (OSRM)",
        timeout=timeout,
    )
    if not isinstance(data, dict):
        raise UpstreamError("Routing service returned an unexpected response.")
    code = data.get("code")
    if code in {"NoRoute", "NoSegment"}:
        routes: list[dict] = []
    elif code != "Ok":
        raise UpstreamError(f"Routing service error: {data.get('message') or code}.")
    else:
        routes = data.get("routes") or []
    cache.set(key, routes, 3600)
    return routes


def _via_candidates(origin: geo.Coord, dest: geo.Coord) -> list[geo.Coord]:
    """Points left and right of the straight origin→destination line."""
    (lon1, lat1), (lon2, lat2) = origin, dest
    kx = math.cos(math.radians((lat1 + lat2) / 2))  # local equirectangular scale
    dx, dy = (lon2 - lon1) * kx, lat2 - lat1
    length = math.hypot(dx, dy)
    if length == 0:
        return []
    nx, ny = -dy / length, dx / length  # unit normal
    # (position along the line, sideways offset as a fraction of its length)
    spots = ((0.5, 0.12), (0.5, -0.12), (0.5, 0.22), (0.5, -0.22), (0.4, 0.17), (0.6, -0.17))
    out = []
    for along, frac in spots:
        mx, my = lon1 * kx + dx * along, lat1 + dy * along
        off = length * frac
        out.append(((mx + nx * off) / kx, my + ny * off))
    return out


def _has_spur(route: Route, step_mi: float = 1.0, gap_mi: float = 4.0, radius_mi: float = 0.3) -> bool:
    """True if the route doubles back on itself (drives to a via point and returns
    the same way), which makes it a useless "alternative"."""
    samples = geo.resample(route.coords, route.cum_mi, step_mi)
    buckets: dict[tuple[int, int], list[int]] = {}
    cell = 0.01
    for i, (lon, lat) in enumerate(samples):
        buckets.setdefault((math.floor(lon / cell), math.floor(lat / cell)), []).append(i)
    min_index_gap = gap_mi / step_mi
    doubled = 0
    for i, (lon, lat) in enumerate(samples):
        kx, ky = math.floor(lon / cell), math.floor(lat / cell)
        hit = False
        for ddx in (-1, 0, 1):
            for ddy in (-1, 0, 1):
                for j in buckets.get((kx + ddx, ky + ddy), ()):
                    if abs(i - j) > min_index_gap:
                        plon, plat = samples[j]
                        if geo.haversine_mi(lat, lon, plat, plon) <= radius_mi:
                            hit = True
                            break
                if hit:
                    break
            if hit:
                break
        doubled += hit
    return doubled > max(3, 0.02 * len(samples))


def get_routes(origin: geo.Coord, dest: geo.Coord, want: int = 3) -> tuple[list[Route], list[str]]:
    """Up to `want` distinct routes, fastest first, plus notes for the user."""
    notes: list[str] = []
    raw = _osrm([origin, dest], alternatives=True)
    routes = [r for r in (_build_route(x, "osrm") for x in raw) if r is not None]
    if not routes:
        raise UpstreamError("No drivable route was found between these places.", status=422)

    if len(routes) < want:
        routes += _extra_routes(origin, dest, routes, want - len(routes))
        if len(routes) < want:
            notes.append(
                f"Only {len(routes)} distinct route(s) exist between these places; "
                "the road network offers no reasonable alternative."
            )

    routes.sort(key=lambda r: r.drive_s)
    return routes[:want], notes


def _extra_routes(origin: geo.Coord, dest: geo.Coord, have: list[Route], need: int) -> list[Route]:
    fastest = min(r.drive_s for r in have)
    vias = _via_candidates(origin, dest)

    def fetch(via: geo.Coord) -> Route | None:
        try:
            raw = _osrm([origin, via, dest], alternatives=False, timeout=VIA_TIMEOUT_S)
        except UpstreamError as exc:  # one failed candidate shouldn't fail the request
            log.warning("via route failed: %s", exc)
            return None
        return _build_route(raw[0], "via", via) if raw else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        candidates = [c for c in pool.map(fetch, vias) if c is not None]

    picked: list[Route] = []
    # First pass is strict about distinctness and detour; the second relaxes both
    # so short trips with few road options still get alternatives where possible.
    for max_overlap, max_detour in ((0.75, 1.35), (0.92, 1.6)):
        while len(picked) < need:
            accepted = have + picked
            index = geo.PointIndex([p for r in accepted for p in geo.resample(r.coords, r.cum_mi, 1.0)])
            best: tuple[float, Route] | None = None
            for cand in candidates:
                if any(cand is p for p in picked) or cand.drive_s > fastest * max_detour:
                    continue
                overlap = geo.overlap_fraction(geo.resample(cand.coords, cand.cum_mi, 2.0), index)
                if overlap > max_overlap or _has_spur(cand):
                    continue
                # Prefer distinct routes, then quicker ones.
                score = overlap + 0.5 * (cand.drive_s / fastest - 1)
                if best is None or score < best[0]:
                    best = (score, cand)
            if best is None:
                break
            picked.append(best[1])
        if len(picked) >= need:
            break
    return picked
