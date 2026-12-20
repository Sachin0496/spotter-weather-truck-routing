from datetime import UTC, datetime, timedelta

import pytest

from routing.services import geo, planner, weather
from routing.services.routing import Route

DEP = datetime(2026, 1, 1, 12, tzinfo=UTC)


def straight_route(miles: float, mph: float = 50.0, lon: float = -95.0) -> Route:
    """A north-going straight route of roughly `miles` at a constant speed."""
    n = 50
    lat_span = miles / 69.09
    coords = [(lon, 35.0 + lat_span * i / n) for i in range(n + 1)]
    cum = geo.cumulative_miles(coords)
    return Route(coords, cum, [d / mph * 3600 for d in cum], "osrm")


def test_checkpoint_miles():
    assert planner.checkpoint_miles(100, 25) == [0, 25, 50, 75, 100]
    assert planner.checkpoint_miles(110, 25) == [0, 25, 50, 75, 100, 110]
    # A final stub shorter than a quarter interval merges into the destination.
    assert planner.checkpoint_miles(103, 25) == [0, 25, 50, 75, 103]
    assert planner.checkpoint_miles(5, 10) == [0, 5]


def test_checkpoints_cover_route_exactly_and_use_eta():
    r = straight_route(230, mph=50)
    cps = planner.build_checkpoints(r, 50, DEP, use_hos=False)
    assert [round(c.mile) for c in cps] == [0, 50, 100, 150, 200, 230]
    assert sum(c.seg_miles for c in cps) == pytest.approx(r.distance_mi)
    assert cps[1].eta == DEP + timedelta(hours=1)  # 50 mi at 50 mph
    assert cps[0].seg_start == 0 and cps[-1].seg_end == pytest.approx(r.distance_mi)


def test_checkpoint_eta_includes_hos_rest():
    r = straight_route(650, mph=50)  # 13 h driving
    cps = planner.build_checkpoints(r, 50, DEP, use_hos=True)
    at_600 = next(c for c in cps if round(c.mile) == 600)  # 12 h driving
    assert at_600.eta == DEP + timedelta(hours=12 + 0.5 + 10)


class FlatSeries:
    """Fake forecast: given conditions everywhere, at all times."""

    def __init__(self, fn):
        self.fn = fn

    def at(self, ts):
        return self.fn(ts)


def fake_fetch(fn):
    def fetch(keys, start, end):
        return {k: FlatSeries(lambda ts, k=k: fn(k, ts)) for k in keys}

    return fetch


def test_evaluate_counts_miles_by_level(monkeypatch):
    windy = straight_route(200, lon=-100.0)
    calm = straight_route(260, lon=-90.0)

    def conditions(key, ts):
        _lat, lon = key
        wind = 48.0 if lon < -95 else 5.0  # Severe wind on the western route
        return weather.Conditions(wind, wind, 0.0, 0.0)

    monkeypatch.setattr(weather, "fetch", fake_fetch(conditions))
    results, notes = planner.evaluate([windy, calm], DEP, load_lb=20_000, interval_mi=25, use_hos=False)
    a, b = results  # A is the faster (shorter) route
    assert a.route is windy and b.route is calm
    assert a.miles_by_level["severe"] == pytest.approx(windy.distance_mi)
    assert b.miles_by_level["low"] == pytest.approx(calm.distance_mi)
    assert notes == []
    best, _, reason, comparisons = planner.recommend(results)
    assert best is b
    assert "fewer Severe miles than Route A" in reason
    assert comparisons[0]["criterion"] == "fewer Severe miles"


def test_heavy_load_turns_severe_wind_into_no_travel(monkeypatch):
    r = straight_route(100)
    monkeypatch.setattr(weather, "fetch", fake_fetch(lambda k, ts: weather.Conditions(50.0, 60.0, 0, 0)))
    light, _ = planner.evaluate([r], DEP, 30_000, 25, False)
    heavy, _ = planner.evaluate([r], DEP, 30_001, 25, False)
    assert light[0].miles_by_level["severe"] == pytest.approx(r.distance_mi)
    assert heavy[0].miles_by_level["no_travel"] == pytest.approx(r.distance_mi)


def test_missing_forecast_is_unknown_not_low(monkeypatch):
    r = straight_route(100)
    monkeypatch.setattr(weather, "fetch", fake_fetch(lambda k, ts: None))
    results, notes = planner.evaluate([r], DEP, 10_000, 25, False)
    assert results[0].unknown_miles == pytest.approx(r.distance_mi)
    assert results[0].avg_risk is None
    assert notes and "no forecast" in notes[0]


def _result(rid, no_travel=0.0, severe=0.0, high=0.0, avg=0.0, hours=10.0):
    r = planner.RouteResult(
        route=None,
        checkpoints=[],
        miles_by_level={"low": 0, "moderate": 0, "high": high, "severe": severe, "no_travel": no_travel},
        unknown_miles=0,
        avg_risk=avg,
        max_risk=None,
        trip_s=hours * 3600,
        arrival=DEP,
        stops=[],
    )
    r.id = rid
    return r


@pytest.mark.parametrize(
    ("a", "b", "winner", "criterion"),
    [
        (dict(severe=10), dict(severe=5, hours=30), "B", "fewer Severe miles"),
        (dict(severe=5, high=50), dict(severe=5, high=10, hours=30), "B", "fewer High miles"),
        (dict(high=10, avg=1.2), dict(high=10, avg=0.4, hours=30), "B", "lower average risk"),
        (dict(avg=0.5, hours=12), dict(avg=0.5, hours=10), "B", "shorter travel time"),
        (dict(no_travel=1, severe=0), dict(severe=300), "B", "fewer No Travel miles"),
        (dict(severe=0.04), dict(severe=0.0, hours=11), "A", "shorter travel time"),  # 0.1 mi resolution
    ],
)
def test_recommendation_order(a, b, winner, criterion):
    best, _, _, comparisons = planner.recommend([_result("A", **a), _result("B", **b)])
    assert best.id == winner
    assert comparisons[0]["criterion"] == criterion


def test_corridor_grid_stays_in_budget_and_near_route():
    line = [(-87.6, 41.9), (-90.2, 38.6), (-95.4, 29.8)]
    grid = planner.corridor_grid([line])
    assert 0 < len(grid.cells) <= planner.HEATMAP_CELL_BUDGET
    index = geo.PointIndex(geo.resample(line, geo.cumulative_miles(line), 2.0))
    for _, _, lat, lon in grid.cells:
        assert index.near(lon, lat, planner.CORRIDOR_RADIUS_MI + 3)
    for r, c, _, _ in grid.cells:
        assert 0 <= r < grid.rows and 0 <= c < grid.cols


@pytest.mark.parametrize(
    ("minute", "wind", "risk"),
    [
        (0, [30.0, 50.0], [1, 4]),
        (45, [45.0, 20.0], [4, 2]),
    ],
)
def test_heatmap_samples_weather_at_slider_times(monkeypatch, minute, wind, risk):
    series = weather.Series(
        t0=int(DEP.timestamp()),
        wind=[30.0, 50.0, 10.0],
        gust=[35.0, 55.0, 15.0],
        rain=[0.8, 0.0, 0.25],
        snow=[1.0, 0.0, 0.5],
    )
    monkeypatch.setattr(weather, "fetch", lambda keys, start, end: dict.fromkeys(keys, series))
    data = planner.heatmap([[(-90.0, 35.0), (-90.0, 35.1)]], DEP.replace(minute=minute), load_lb=35_000)
    cell = data["cells"][0]
    # Wind is interpolated before applying the load rule. Precipitation is the
    # total for the containing hour, and no forecast extends into the third hour.
    assert cell["wind"][:3] == [*wind, None]
    assert cell["risk"][:3] == [*risk, None]
    assert cell["rain"][:3] == [0.0, 0.25, None]
    assert cell["snow"][:3] == [0.0, 0.5, None]
