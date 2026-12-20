"""Hourly forecasts from Open-Meteo, fetched in batches and cached per grid point.

Points are snapped to a small lat/lon grid before fetching. Forecast models are
gridded anyway (HRRR is 3 km, GFS ~13-25 km), so neighbouring checkpoints and
heatmap cells that snap to the same point share one forecast. That keeps the
number of upstream locations bounded and lets the three routes, which often
share highway, reuse each other's data.

Units requested: wind in mph, precipitation in inches. Open-Meteo reports
precipitation values per hour as the total over the *preceding* hour, i.e. the
value stamped 14:00 is the in/hr rate between 13:00 and 14:00.
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime

from django.conf import settings
from django.core.cache import cache

from .upstream import UpstreamError, get_json

log = logging.getLogger(__name__)

BATCH = 100
HOURLY_VARS = "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall"
FORECAST_HORIZON_DAYS = 16  # Open-Meteo's maximum
CACHE_SECONDS = 30 * 60  # forecasts update hourly; half an hour is fresh enough

GridKey = tuple[float, float]  # (lat, lon) after snapping


def snap(lat: float, lon: float, res: float) -> GridKey:
    return (round(round(lat / res) * res, 4), round(round(lon / res) * res, 4))


@dataclass(frozen=True)
class Conditions:
    wind_mph: float
    gust_mph: float
    rain_in_hr: float
    snow_in_hr: float


@dataclass
class Series:
    """Hourly values for one location; t0 is the epoch second of the first hour."""

    t0: int
    wind: list[float | None]
    gust: list[float | None]
    rain: list[float | None]  # rain + convective showers, in/hr
    snow: list[float | None]  # snowfall, in/hr

    def at(self, ts: float) -> Conditions | None:
        """Conditions at epoch second `ts`, or None if outside the forecast."""
        pos = (ts - self.t0) / 3600.0
        n = len(self.wind)
        if pos < 0 or pos > n - 1:
            return None
        i0 = math.floor(pos)
        i1 = min(i0 + 1, n - 1)
        frac = pos - i0
        # Wind is an instantaneous value: interpolate between the two hours.
        wind = _lerp(self.wind[i0], self.wind[i1], frac)
        gust = _lerp(self.gust[i0], self.gust[i1], frac)
        # Precipitation is a per-hour total stamped at the hour's end.
        j = min(math.ceil(pos), n - 1)
        rain, snow = self.rain[j], self.snow[j]
        if wind is None or rain is None or snow is None:
            return None
        return Conditions(wind, gust if gust is not None else wind, rain, snow)

    def hourly(self, ts: float) -> Conditions | None:
        """Heatmap wind at `ts` and precipitation for the hour containing it."""
        elapsed = ts - self.t0
        if elapsed % 3600:
            return self.at(ts)
        # At a boundary the heatmap shows the hour ahead, while at() uses
        # the precipitation total for the hour that just ended.
        i = int(elapsed // 3600)
        if i < 0 or i + 1 > len(self.wind) - 1:
            return None
        wind, rain, snow = self.wind[i], self.rain[i + 1], self.snow[i + 1]
        if wind is None or rain is None or snow is None:
            return None
        gust = self.gust[i]
        return Conditions(wind, gust if gust is not None else wind, rain, snow)


def _lerp(a: float | None, b: float | None, t: float) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return a + (b - a) * t


def _parse(block: dict) -> Series:
    hourly = block["hourly"]
    first = datetime.fromisoformat(hourly["time"][0]).replace(tzinfo=UTC)
    rain = [_add(r, s) for r, s in zip(hourly["rain"], hourly["showers"], strict=False)]
    return Series(
        t0=int(first.timestamp()),
        wind=hourly["wind_speed_10m"],
        gust=hourly["wind_gusts_10m"],
        rain=rain,
        snow=hourly["snowfall"],
    )


def _add(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    return (a or 0.0) + (b or 0.0)


def _cache_key(key: GridKey, start: date, end: date) -> str:
    return f"wx:{key[0]:.4f},{key[1]:.4f}:{start.isoformat()}:{end.isoformat()}"


def _fetch_batch(keys: list[GridKey], start: date, end: date) -> dict[GridKey, Series]:
    params = {
        "latitude": ",".join(f"{lat:.4f}" for lat, _ in keys),
        "longitude": ",".join(f"{lon:.4f}" for _, lon in keys),
        "hourly": HOURLY_VARS,
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "GMT",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY
    data = get_json(settings.OPEN_METEO_URL, params, service="Weather service (Open-Meteo)")
    if isinstance(data, dict) and data.get("error"):
        raise UpstreamError(f"Weather service error: {data.get('reason', 'unknown')}.")
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(keys):
        raise UpstreamError("Weather service returned a different number of locations than requested.")
    out: dict[GridKey, Series] = {}
    for key, block in zip(keys, blocks, strict=True):
        series = _parse(block)
        cache.set(_cache_key(key, start, end), series, CACHE_SECONDS)
        out[key] = series
    return out


def fetch(keys: set[GridKey], start: date, end: date) -> dict[GridKey, Series]:
    """Hourly series covering [start, end] (UTC dates, inclusive) for each grid key."""
    result: dict[GridKey, Series] = {}
    missing: list[GridKey] = []
    for key in sorted(keys):
        hit = cache.get(_cache_key(key, start, end))
        if hit is not None:
            result[key] = hit
        else:
            missing.append(key)
    batches = [missing[i : i + BATCH] for i in range(0, len(missing), BATCH)]
    if not batches:
        return result
    with ThreadPoolExecutor(max_workers=3) as pool:
        parts = list(pool.map(lambda b: _fetch_batch_safe(b, start, end), batches))
    errors = [p for p in parts if isinstance(p, UpstreamError)]
    for part in parts:
        if not isinstance(part, UpstreamError):
            result.update(part)
    if errors and not result:
        raise errors[0]
    # Partial failures leave some points without a forecast; callers report
    # those stretches as "unknown" instead of failing the whole request.
    return result


def _fetch_batch_safe(keys: list[GridKey], start: date, end: date) -> dict[GridKey, Series] | UpstreamError:
    """One retry after a short pause: Open-Meteo occasionally sheds bursts of load."""
    for attempt in range(2):
        try:
            return _fetch_batch(keys, start, end)
        except UpstreamError as exc:
            if attempt == 1 or (exc.status == 503 and "rate limit" in str(exc)):
                log.warning("weather batch of %d points failed: %s", len(keys), exc)
                return exc
            time.sleep(1.0)
    raise AssertionError("unreachable")


def date_window(start: datetime, end: datetime) -> tuple[date, date]:
    """UTC date range to request, clipped to the provider's forecast horizon."""
    today = datetime.now(UTC).date()
    first = min(start.astimezone(UTC).date(), today)
    last_allowed = date.fromordinal(today.toordinal() + FORECAST_HORIZON_DAYS - 1)
    last = min(end.astimezone(UTC).date(), last_allowed)
    return first, max(first, last)


def pick_resolution(points: list[tuple[float, float]], budget: int, base: float = 0.1) -> float:
    """Smallest snap resolution (>= base) that keeps unique grid points within budget."""
    res = base
    while res < 1.0:
        if len({snap(lat, lon, res) for lat, lon in points}) <= budget:
            return res
        res = round(res + 0.05, 2)
    return res
