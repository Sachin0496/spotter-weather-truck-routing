"""Trip planning: checkpoints, ETAs, weather risk per route, and the recommendation.

Checkpoints sit every `interval` miles along each route (plus the origin and the
destination). The weather at a checkpoint is the forecast for the moment the
truck is expected to be there, and each checkpoint stands for the stretch of
road around it (half-way to its neighbours on each side), so the per-level
miles of a route add up exactly to its length.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import geo, hos, weather
from .risk import RISK_LABELS, Risk, assess
from .routing import Route

# Budget of distinct forecast locations per plan. Open-Meteo's free tier counts
# each location as one call (600/minute), so we coarsen the snap grid on very
# long trips rather than risk being rate limited.
CHECKPOINT_LOCATION_BUDGET = 250
ROUTE_LETTERS = "ABCDE"
LEVEL_KEYS = ("low", "moderate", "high", "severe", "no_travel")


@dataclass
class Checkpoint:
    mile: float
    lon: float
    lat: float
    drive_s: float
    eta: datetime
    seg_start: float
    seg_end: float
    conditions: weather.Conditions | None = None
    assessment: object = None

    @property
    def seg_miles(self) -> float:
        return self.seg_end - self.seg_start


def checkpoint_miles(total_mi: float, interval_mi: float) -> list[float]:
    """0, interval, 2*interval, ... and the destination (skipping a final
    checkpoint closer than a quarter interval to the previous one)."""
    miles = [0.0]
    k = 1
    while k * interval_mi < total_mi - 0.25 * interval_mi:
        miles.append(k * interval_mi)
        k += 1
    miles.append(total_mi)
    return miles


def build_checkpoints(route: Route, interval_mi: float, departure: datetime, use_hos: bool) -> list[Checkpoint]:
    miles = checkpoint_miles(route.distance_mi, interval_mi)
    out = []
    for i, m in enumerate(miles):
        lon, lat = geo.point_at(route.coords, route.cum_mi, m)
        drive_s = geo.interpolate_along(route.cum_mi, route.cum_drive_s, m)
        eta = departure + timedelta(seconds=hos.clock_offset(drive_s, use_hos))
        seg_start = 0.0 if i == 0 else (miles[i - 1] + m) / 2
        seg_end = route.distance_mi if i == len(miles) - 1 else (m + miles[i + 1]) / 2
        out.append(Checkpoint(m, lon, lat, drive_s, eta, seg_start, seg_end))
    return out


@dataclass
class RouteResult:
    route: Route
    checkpoints: list[Checkpoint]
    miles_by_level: dict[str, float]
    unknown_miles: float
    avg_risk: float | None
    max_risk: Risk | None
    trip_s: float
    arrival: datetime
    stops: list[hos.Stop]
    id: str = ""

    def rank_key(self) -> tuple:
        """Lexicographic preference from the spec, with No Travel miles first
        (they are strictly worse than Severe). Miles are compared to 0.1 mi and
        average risk to 0.01 so floating-point noise can't decide a ranking."""
        m = self.miles_by_level
        return (
            round(m["no_travel"], 1),
            round(m["severe"], 1),
            round(m["high"], 1),
            round(self.avg_risk if self.avg_risk is not None else 99.0, 2),
            round(self.trip_s / 60),
        )


def evaluate(
    routes: list[Route],
    departure: datetime,
    load_lb: float,
    interval_mi: float,
    use_hos: bool,
) -> tuple[list[RouteResult], list[str]]:
    all_cps = [build_checkpoints(r, interval_mi, departure, use_hos) for r in routes]

    # One weather fetch for every checkpoint of every route.
    pts = [(cp.lat, cp.lon) for cps in all_cps for cp in cps]
    res = weather.pick_resolution(pts, CHECKPOINT_LOCATION_BUDGET)
    last_eta = max(cps[-1].eta for cps in all_cps)
    # Same window the heatmap asks for (when the trip is shorter), so the two share cache entries.
    start, end = weather.date_window(departure, max(last_eta, departure + timedelta(hours=HEATMAP_HOURS + 1)))
    series = weather.fetch({weather.snap(lat, lon, res) for lat, lon in pts}, start, end)

    results = []
    for route, cps in zip(routes, all_cps, strict=True):
        by_level = dict.fromkeys(LEVEL_KEYS, 0.0)
        unknown = 0.0
        weighted = 0.0
        max_risk: Risk | None = None
        for cp in cps:
            s = series.get(weather.snap(cp.lat, cp.lon, res))
            cp.conditions = s.at(cp.eta.timestamp()) if s else None
            if cp.conditions is None:
                unknown += cp.seg_miles
                continue
            c = cp.conditions
            a = assess(c.wind_mph, c.rain_in_hr, c.snow_in_hr, load_lb)
            cp.assessment = a
            by_level[LEVEL_KEYS[a.risk]] += cp.seg_miles
            weighted += a.risk * cp.seg_miles
            max_risk = a.risk if max_risk is None else max(max_risk, a.risk)
        known = route.distance_mi - unknown
        total_drive = route.drive_s
        trip_s = hos.clock_offset(total_drive, use_hos)
        results.append(
            RouteResult(
                route=route,
                checkpoints=cps,
                miles_by_level=by_level,
                unknown_miles=unknown,
                avg_risk=(weighted / known) if known > 0 else None,
                max_risk=max_risk,
                trip_s=trip_s,
                arrival=departure + timedelta(seconds=trip_s),
                stops=hos.stops_for(total_drive, use_hos),
            )
        )

    # Fastest route is A; letters stay stable when the recommendation changes.
    for i, r in enumerate(sorted(results, key=lambda r: r.trip_s)):
        r.id = ROUTE_LETTERS[i]
    results.sort(key=lambda r: r.id)
    notes = [
        f"Route {r.id}: {r.unknown_miles:.0f} mi have no forecast (beyond the "
        f"{weather.FORECAST_HORIZON_DAYS}-day horizon or the weather service did not answer) and are not rated."
        for r in results
        if r.unknown_miles > 0.5
    ]
    return results, notes


CRITERIA = (
    # (index in rank_key, how the winner compares)
    (0, "fewer No Travel miles"),
    (1, "fewer Severe miles"),
    (2, "fewer High miles"),
    (3, "lower average risk"),
    (4, "shorter travel time"),
)


def recommend(results: list[RouteResult]) -> tuple[RouteResult, list[RouteResult], str, list[dict]]:
    """Best route, full ranking, a one-line reason, and why it beats each other route.

    Each comparison names the first criterion (in the spec's order) on which the
    recommended route is better than that route.
    """
    ranking = sorted(results, key=lambda r: (r.rank_key(), r.id))
    best = ranking[0]
    bk = best.rank_key()
    comparisons = []
    for other in ranking[1:]:
        ok = other.rank_key()
        idx = next((i for i, _ in CRITERIA if bk[i] != ok[i]), None)
        if idx is None:
            comparisons.append({"route": other.id, "criterion": None, "text": f"equivalent to Route {other.id}"})
            continue
        phrase = CRITERIA[idx][1]
        comparisons.append(
            {
                "route": other.id,
                "criterion": phrase,
                "text": f"{phrase} than Route {other.id} ({_fmt(bk[idx], idx)} vs {_fmt(ok[idx], idx)})",
            }
        )
    if not comparisons:
        return best, ranking, "Only one route is available.", comparisons
    reason = f"Route {best.id}: " + "; ".join(c["text"] for c in comparisons) + "."
    return best, ranking, reason, comparisons


def _fmt(value: float, idx: int) -> str:
    if idx == 3:
        return f"{value:.2f}"
    if idx == 4:
        h, m = divmod(int(value), 60)
        return f"{h}h {m:02d}m"
    return f"{value:.1f} mi"


# --- Heatmap corridor -------------------------------------------------------

CORRIDOR_RADIUS_MI = 35.0
HEATMAP_CELL_BUDGET = 300
HEATMAP_HOURS = 48


@dataclass
class Grid:
    west: float
    east: float
    north: float
    south: float
    cols: int
    rows: int
    cells: list[tuple[int, int, float, float]]  # (row, col, lat, lon)
    resolution_deg: float


def corridor_grid(lines: list[list[geo.Coord]]) -> Grid:
    """Grid cells (regular in longitude and in Web Mercator y) within
    CORRIDOR_RADIUS_MI of any route line, sized to stay within the cell budget."""
    samples = [p for line in lines for p in geo.resample(line, geo.cumulative_miles(line), 5.0)]
    index = geo.PointIndex(samples, cell_deg=0.25)
    lons = [p[0] for p in samples]
    lats = [p[1] for p in samples]
    margin_lat = CORRIDOR_RADIUS_MI / 69.0
    mid_lat = (min(lats) + max(lats)) / 2
    margin_lon = margin_lat / max(math.cos(math.radians(mid_lat)), 0.1)
    west, east = min(lons) - margin_lon, max(lons) + margin_lon
    south, north = min(lats) - margin_lat, max(lats) + margin_lat

    step = 0.1  # degrees of longitude per cell
    while True:
        grid = _grid(west, east, south, north, step, index)
        if len(grid.cells) <= HEATMAP_CELL_BUDGET or step > 2:
            return grid
        step = round(step * 1.15, 4)


def _grid(west, east, south, north, step, index) -> Grid:
    cols = max(2, math.ceil((east - west) / step))
    y_s, y_n = geo.lat_to_merc_y(south), geo.lat_to_merc_y(north)
    ystep = math.radians(step)  # same on-screen size as the longitude step
    rows = max(2, math.ceil((y_n - y_s) / ystep))
    east = west + cols * step
    y_n = y_s + rows * ystep
    cells = []
    for r in range(rows):  # row 0 is the northern edge (image order)
        lat = geo.merc_y_to_lat(y_n - (r + 0.5) * ystep)
        for c in range(cols):
            lon = west + (c + 0.5) * step
            if index.near(lon, lat, CORRIDOR_RADIUS_MI):
                cells.append((r, c, lat, lon))
    return Grid(west, east, geo.merc_y_to_lat(y_n), south, cols, rows, cells, step)


def heatmap(lines: list[list[geo.Coord]], departure: datetime, load_lb: float) -> dict:
    """Load-aware risk plus raw wind/rain/snow for every corridor cell, for each
    hour from the departure hour to 48 hours later."""
    grid = corridor_grid(lines)
    start_ts = int(departure.replace(minute=0, second=0, microsecond=0).timestamp())
    hours = [start_ts + h * 3600 for h in range(HEATMAP_HOURS + 1)]
    start, end = weather.date_window(departure, departure + timedelta(hours=HEATMAP_HOURS + 1))
    res = min(grid.resolution_deg, 0.1)
    series = weather.fetch({weather.snap(lat, lon, res) for _, _, lat, lon in grid.cells}, start, end)

    cells = []
    for row, col, lat, lon in grid.cells:
        s = series.get(weather.snap(lat, lon, res))
        risk, wind, rain, snow = [], [], [], []
        for ts in hours:
            c = s.hourly(ts) if s else None
            if c is None:
                risk.append(None)
                wind.append(None)
                rain.append(None)
                snow.append(None)
                continue
            risk.append(int(assess(c.wind_mph, c.rain_in_hr, c.snow_in_hr, load_lb).risk))
            wind.append(round(c.wind_mph, 1))
            rain.append(round(c.rain_in_hr, 3))
            snow.append(round(c.snow_in_hr, 3))
        cells.append(
            {
                "r": row,
                "c": col,
                "lat": round(lat, 4),
                "lon": round(lon, 4),
                "risk": risk,
                "wind": wind,
                "rain": rain,
                "snow": snow,
            }
        )
    return {
        "bounds": {"west": grid.west, "east": grid.east, "north": grid.north, "south": grid.south},
        "cols": grid.cols,
        "rows": grid.rows,
        "hours": [datetime.fromtimestamp(ts, UTC).isoformat() for ts in hours],
        "cells": cells,
        "levels": [RISK_LABELS[r] for r in Risk],
    }
