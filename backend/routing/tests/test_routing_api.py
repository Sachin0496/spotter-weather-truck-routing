from datetime import UTC, datetime, timedelta, timezone

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from routing.services import geo, routing, weather


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


def osrm_route(coords, mph=55.0):
    cum = geo.cumulative_miles(coords)
    durations = [(cum[i + 1] - cum[i]) / mph * 3600 for i in range(len(coords) - 1)]
    return {
        "geometry": {"coordinates": [list(c) for c in coords]},
        "duration": sum(durations),
        "legs": [{"annotation": {"duration": durations}, "summary": "I 55"}],
    }


def line(lon1, lat1, lon2, lat2, n=60, bow=0.0):
    """A polyline with an optional sideways bow so routes can be made distinct."""
    pts = []
    for i in range(n + 1):
        t = i / n
        pts.append((lon1 + (lon2 - lon1) * t + bow * 4 * t * (1 - t), lat1 + (lat2 - lat1) * t))
    return pts


ORIGIN, DEST = (-90.0, 30.0), (-90.0, 36.0)


def test_build_route_caps_truck_speed():
    coords = line(*ORIGIN, *DEST)
    raw = osrm_route(coords, mph=80)
    r = routing._build_route(raw, "osrm")
    assert r.distance_mi / (r.drive_s / 3600) == pytest.approx(routing.TRUCK_MAX_MPH, rel=1e-6)


def test_via_fallback_adds_distinct_routes(monkeypatch):
    def fake_osrm(points, alternatives, timeout=None):
        if alternatives:
            return [osrm_route(line(*ORIGIN, *DEST))]
        via_lon = points[1][0]
        return [osrm_route(line(*ORIGIN, *DEST, bow=(via_lon - ORIGIN[0]) * 0.9))]

    monkeypatch.setattr(routing, "_osrm", fake_osrm)
    routes, notes = routing.get_routes(ORIGIN, DEST)
    assert len(routes) == 3
    assert notes == []
    assert routes[0].source == "osrm"
    assert {r.source for r in routes[1:]} == {"via"}
    assert routes == sorted(routes, key=lambda r: r.drive_s)


def test_spur_routes_are_rejected():
    out = line(-90, 30, -90, 31)
    spur = out + list(reversed(out))[1:] + line(-90, 30, -90, 32)[1:]
    r = routing._build_route(osrm_route(spur), "via")
    assert routing._has_spur(r)
    assert not routing._has_spur(routing._build_route(osrm_route(line(-90, 30, -90, 32)), "via"))


def test_too_few_routes_is_reported(monkeypatch):
    monkeypatch.setattr(routing, "_osrm", lambda points, alternatives, timeout=None: [osrm_route(line(*ORIGIN, *DEST))])
    routes, notes = routing.get_routes(ORIGIN, DEST)
    assert len(routes) == 1
    assert "Only 1 distinct route" in notes[0]


# --- API -------------------------------------------------------------------


def calm_fetch(keys, start, end):
    t0 = int(datetime.combine(start, datetime.min.time(), tzinfo=UTC).timestamp())
    hours = ((end - start).days + 1) * 24
    return {k: weather.Series(t0, [10.0] * hours, [15.0] * hours, [0.0] * hours, [0.0] * hours) for k in keys}


@pytest.fixture
def stub_upstream(monkeypatch):
    def fake_osrm(points, alternatives, timeout=None):
        if alternatives:
            return [osrm_route(line(*ORIGIN, *DEST)), osrm_route(line(*ORIGIN, *DEST, bow=1.0), mph=50)]
        return [osrm_route(line(*ORIGIN, *DEST, bow=-1.2), mph=45)]

    monkeypatch.setattr(routing, "_osrm", fake_osrm)
    monkeypatch.setattr(weather, "fetch", calm_fetch)


def departure(hours=1):
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def test_plan_endpoint(stub_upstream):
    body = {
        "origin": {"lat": 30.0, "lon": -90.0, "label": "New Orleans"},
        "destination": "36.0, -90.0",
        "departure": departure(),
        "load_lb": 35000,
        "interval_mi": 50,
    }
    resp = APIClient().post("/api/plan", body, format="json")
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert [r["id"] for r in data["routes"]] == ["A", "B", "C"]
    assert data["recommended"] == "A"  # all calm -> fastest wins
    assert "shorter travel time" in data["reason"]
    r = data["routes"][0]
    assert r["checkpoints"][0]["mile"] == 0
    assert r["checkpoints"][0]["risk"] == 0
    total = sum(r["summary"]["miles_by_level"].values())
    assert total == pytest.approx(r["distance_mi"], abs=0.2)
    assert r["corridor"] and r["geometry"]


def test_plan_validation_errors(stub_upstream):
    client = APIClient()
    resp = client.post(
        "/api/plan", {"origin": "", "destination": "x", "departure": "2020-01-01T00:00:00Z"}, format="json"
    )
    assert resp.status_code == 400
    fields = resp.json()["fields"]
    assert {"origin", "departure", "load_lb"} <= set(fields)

    naive = (datetime.now() + timedelta(hours=1)).replace(microsecond=0).isoformat()
    resp = client.post(
        "/api/plan",
        {"origin": "30,-90", "destination": "36,-90", "departure": naive, "load_lb": 1},
        format="json",
    )
    assert resp.status_code == 400
    assert "timezone" in str(resp.json()["fields"]["departure"])

    resp = client.post(
        "/api/plan",
        {"origin": "30,-90", "destination": "36,-90", "departure": departure(24 * 8), "load_lb": 1},
        format="json",
    )
    assert resp.status_code == 400


def test_plan_same_place_rejected(stub_upstream):
    body = {"origin": "30,-90", "destination": "30.001,-90", "departure": departure(), "load_lb": 1}
    resp = APIClient().post("/api/plan", body, format="json")
    assert resp.status_code == 400


def test_upstream_errors_become_json(monkeypatch):
    def boom(points, alternatives, timeout=None):
        raise routing.UpstreamError("Routing service (OSRM) is unreachable (ConnectTimeout).")

    monkeypatch.setattr(routing, "_osrm", boom)
    body = {"origin": "30,-90", "destination": "36,-90", "departure": departure(), "load_lb": 1}
    resp = APIClient().post("/api/plan", body, format="json")
    assert resp.status_code == 502
    assert "unreachable" in resp.json()["error"]


def test_heatmap_endpoint(stub_upstream):
    # A non-UTC departure between forecast hours, crossing midnight UTC at +1 h.
    dep = (datetime.now(UTC) + timedelta(days=1)).replace(hour=23, minute=45, second=12, microsecond=345000)
    local = dep.astimezone(timezone(timedelta(hours=5, minutes=30)))
    body = {"routes": [line(*ORIGIN, *DEST, n=20)], "departure": local.isoformat(), "load_lb": 50000}
    resp = APIClient().post("/api/heatmap", body, format="json")
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data["hours"] == [(dep + timedelta(hours=h)).isoformat() for h in range(49)]
    assert data["cells"] and len(data["cells"][0]["risk"]) == 49
    assert data["cells"][0]["risk"][0] == 0
    assert set(data["bounds"]) == {"west", "east", "north", "south"}


def test_geocode_latlon_shortcut():
    resp = APIClient().get("/api/geocode", {"q": "41.88, -87.63"})
    assert resp.json()["results"][0]["lat"] == pytest.approx(41.88)


def test_geocode_falls_back_to_open_meteo(monkeypatch):
    from routing.services import geocode
    from routing.services.upstream import UpstreamError

    def fake_get_json(url, params=None, *, service, timeout=None):
        if "Photon" in service:
            raise UpstreamError("Place search (Photon) is unreachable (ConnectionError).")
        assert params["name"] == "Springfield"
        return {
            "results": [
                {
                    "name": "Springfield",
                    "admin1": "Missouri",
                    "country_code": "US",
                    "population": 160000,
                    "latitude": 37.2,
                    "longitude": -93.3,
                },
                {
                    "name": "Springfield",
                    "admin1": "Illinois",
                    "country_code": "US",
                    "population": 114000,
                    "latitude": 39.8,
                    "longitude": -89.6,
                },
            ]
        }

    monkeypatch.setattr(geocode, "get_json", fake_get_json)
    hits = geocode.search("Springfield, IL")
    assert hits[0] == {"label": "Springfield, Illinois", "lat": 39.8, "lon": -89.6}
    assert len(hits) == 2


def test_geocode_reports_photon_error_when_fallback_also_fails(monkeypatch):
    from routing.services import geocode
    from routing.services.upstream import UpstreamError

    def fake_get_json(url, params=None, *, service, timeout=None):
        raise UpstreamError(f"{service} is unreachable (ConnectionError).")

    monkeypatch.setattr(geocode, "get_json", fake_get_json)
    with pytest.raises(UpstreamError, match="Photon"):
        geocode.search("Nowhere")
