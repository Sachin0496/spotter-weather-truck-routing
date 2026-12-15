from datetime import UTC, datetime

import pytest

from routing.services import geo, weather


def test_haversine_known_distance():
    # Chicago -> Houston great-circle distance is ~940 mi.
    assert geo.haversine_mi(41.8781, -87.6298, 29.7604, -95.3698) == pytest.approx(940, abs=5)


def test_point_at_and_interpolate():
    line = [(0.0, 0.0), (0.0, 1.0), (0.0, 2.0)]
    cum = geo.cumulative_miles(line)
    assert cum[1] == pytest.approx(69.09, abs=0.1)
    lon, lat = geo.point_at(line, cum, cum[-1] / 4)
    assert (lon, lat) == pytest.approx((0.0, 0.5))
    assert geo.interpolate_along(cum, [0, 10, 20], cum[1] * 1.5) == pytest.approx(15)
    assert geo.point_at(line, cum, -5) == line[0]
    assert geo.point_at(line, cum, 1e9) == line[-1]


def test_resample_includes_ends_and_even_steps():
    line = [(0.0, 0.0), (0.0, 1.0)]
    cum = geo.cumulative_miles(line)
    pts = geo.resample(line, cum, 10)
    assert pts[0] == line[0]
    assert pts[-1] == pytest.approx(line[-1])
    assert len(pts) == 8  # 69 mi / 10 -> 7 steps


def test_point_index_near():
    idx = geo.PointIndex([(-90.0, 40.0)])
    assert idx.near(-90.0, 40.01, 1.0)
    assert not idx.near(-90.0, 40.1, 1.0)


def test_mercator_roundtrip():
    for lat in (-60, 0, 12.5, 45, 70):
        assert geo.merc_y_to_lat(geo.lat_to_merc_y(lat)) == pytest.approx(lat)


def _series():
    t0 = int(datetime(2026, 1, 1, 0, tzinfo=UTC).timestamp())
    return weather.Series(
        t0=t0,
        wind=[10.0, 20.0, 30.0],
        gust=[15.0, 25.0, None],
        rain=[0.0, 0.2, 0.4],  # value at hour h = total over (h-1, h]
        snow=[0.0, 0.0, 1.0],
    ), t0


def test_series_interpolates_wind_and_uses_period_ending_precip():
    s, t0 = _series()
    c = s.at(t0 + 1800)  # 00:30 -> wind halfway, precip from the 01:00 bucket
    assert c.wind_mph == pytest.approx(15)
    assert c.rain_in_hr == pytest.approx(0.2)
    c = s.at(t0 + 3600 + 900)  # 01:15 -> 02:00 bucket
    assert c.wind_mph == pytest.approx(22.5)
    assert c.rain_in_hr == pytest.approx(0.4)
    assert c.snow_in_hr == pytest.approx(1.0)


def test_series_outside_range_is_none():
    s, t0 = _series()
    assert s.at(t0 - 1) is None
    assert s.at(t0 + 2 * 3600 + 1) is None


def test_series_hourly_for_heatmap():
    s, t0 = _series()
    c = s.hourly(t0 + 3600)  # hour 01:00-02:00
    assert c.wind_mph == 20
    assert c.rain_in_hr == pytest.approx(0.4)
    assert s.hourly(t0 + 2 * 3600) is None  # no following bucket


def test_parse_adds_showers_to_rain():
    block = {
        "hourly": {
            "time": ["2026-01-01T00:00", "2026-01-01T01:00"],
            "wind_speed_10m": [5, 6],
            "wind_gusts_10m": [7, 8],
            "rain": [0.1, None],
            "showers": [0.05, None],
            "snowfall": [0, 0],
        }
    }
    s = weather._parse(block)
    assert s.t0 == int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
    assert s.rain == [pytest.approx(0.15), None]


def test_snap_and_resolution_budget():
    assert weather.snap(41.876, -87.624, 0.1) == (41.9, -87.6)
    pts = [(30 + i * 0.1, -90.0) for i in range(100)]
    res = weather.pick_resolution(pts, budget=30)
    assert len({weather.snap(a, b, res) for a, b in pts}) <= 30
