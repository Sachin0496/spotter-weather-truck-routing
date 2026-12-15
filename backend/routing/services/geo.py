"""Small geometry helpers on (lon, lat) polylines. Distances are in miles."""

from __future__ import annotations

import itertools
import math
from bisect import bisect_left
from collections.abc import Sequence

EARTH_RADIUS_MI = 3958.7613

Coord = tuple[float, float]  # (lon, lat), GeoJSON order


def haversine_mi(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(min(1.0, math.sqrt(a)))


def cumulative_miles(coords: Sequence[Coord]) -> list[float]:
    """Running distance (miles) at each vertex; first entry is 0."""
    out = [0.0]
    for (lon1, lat1), (lon2, lat2) in itertools.pairwise(coords):
        out.append(out[-1] + haversine_mi(lat1, lon1, lat2, lon2))
    return out


def interpolate_along(cum: Sequence[float], values: Sequence[float], at: float) -> float:
    """Linearly interpolate `values` (one per vertex) at distance `at` along the line."""
    if at <= cum[0]:
        return values[0]
    if at >= cum[-1]:
        return values[-1]
    i = bisect_left(cum, at)
    span = cum[i] - cum[i - 1]
    t = 0.0 if span == 0 else (at - cum[i - 1]) / span
    return values[i - 1] + t * (values[i] - values[i - 1])


def point_at(coords: Sequence[Coord], cum: Sequence[float], at: float) -> Coord:
    """The (lon, lat) point `at` miles along the polyline."""
    if at <= 0:
        return coords[0]
    if at >= cum[-1]:
        return coords[-1]
    i = bisect_left(cum, at)
    span = cum[i] - cum[i - 1]
    t = 0.0 if span == 0 else (at - cum[i - 1]) / span
    (lon1, lat1), (lon2, lat2) = coords[i - 1], coords[i]
    return (lon1 + t * (lon2 - lon1), lat1 + t * (lat2 - lat1))


def thin(coords: Sequence[Coord], cum: Sequence[float], min_gap_mi: float) -> list[Coord]:
    """Drop vertices closer than `min_gap_mi` to the last kept one (keeps both ends).

    Used to shrink display geometry; ETAs are computed on the full geometry.
    """
    if len(coords) <= 2:
        return list(coords)
    kept = [coords[0]]
    last = cum[0]
    for c, d in zip(coords[1:-1], cum[1:-1], strict=False):
        if d - last >= min_gap_mi:
            kept.append(c)
            last = d
    kept.append(coords[-1])
    return kept


class PointIndex:
    """Grid bucket index for "is any indexed point within r miles of p?" queries."""

    def __init__(self, points: Sequence[Coord], cell_deg: float = 0.1):
        self.cell = cell_deg
        self.buckets: dict[tuple[int, int], list[Coord]] = {}
        for lon, lat in points:
            self.buckets.setdefault(self._key(lon, lat), []).append((lon, lat))

    def _key(self, lon: float, lat: float) -> tuple[int, int]:
        return (math.floor(lon / self.cell), math.floor(lat / self.cell))

    def near(self, lon: float, lat: float, radius_mi: float) -> bool:
        # One degree of latitude is ~69 mi; longitude cells shrink with cos(lat),
        # so widen the search ring accordingly.
        lat_cells = math.ceil(radius_mi / 69.0 / self.cell)
        lon_cells = math.ceil(radius_mi / (69.0 * max(math.cos(math.radians(lat)), 0.05)) / self.cell)
        kx, ky = self._key(lon, lat)
        for dx in range(-lon_cells, lon_cells + 1):
            for dy in range(-lat_cells, lat_cells + 1):
                for plon, plat in self.buckets.get((kx + dx, ky + dy), ()):
                    if haversine_mi(lat, lon, plat, plon) <= radius_mi:
                        return True
        return False


def resample(coords: Sequence[Coord], cum: Sequence[float], step_mi: float) -> list[Coord]:
    """Points every `step_mi` miles along the line, including both ends."""
    total = cum[-1]
    n = max(1, math.ceil(total / step_mi))
    return [point_at(coords, cum, total * k / n) for k in range(n + 1)]


def overlap_fraction(candidate: Sequence[Coord], existing: PointIndex, radius_mi: float = 1.5) -> float:
    """Share of `candidate` sample points lying within `radius_mi` of an existing route."""
    if not candidate:
        return 1.0
    hits = sum(1 for lon, lat in candidate if existing.near(lon, lat, radius_mi))
    return hits / len(candidate)


# Web Mercator latitude helpers, used to lay the heatmap grid out in the same
# projection the map renders in (so an image overlay lines up exactly).
def lat_to_merc_y(lat: float) -> float:
    lat = max(min(lat, 85.0), -85.0)
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def merc_y_to_lat(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(y)) - math.pi / 2)
