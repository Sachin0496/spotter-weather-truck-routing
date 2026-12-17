"""HTTP endpoints. Business logic lives in routing.services."""

from __future__ import annotations

import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .serializers import HeatmapRequestSerializer, PlanRequestSerializer
from .services import dns, geo, geocode, planner
from .services.risk import RISK_LABELS
from .services.routing import get_routes
from .services.upstream import UpstreamError, get_json

log = logging.getLogger(__name__)


def exception_handler(exc, context):
    if isinstance(exc, UpstreamError):
        return Response({"error": str(exc)}, status=exc.status)
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and "error" not in response.data:
        response.data = {"error": "Invalid request.", "fields": response.data}
    return response


@api_view(["GET"])
def health(request: Request) -> Response:
    """Liveness check. `?deep=1` also checks that each upstream provider answers."""
    if request.query_params.get("deep") != "1":
        return Response({"status": "ok"})
    probes = {
        "photon": (settings.PHOTON_URL, {"q": "Denver", "limit": 1}),
        "open_meteo_geocode": (settings.OPEN_METEO_GEOCODE_URL, {"name": "Denver", "count": 1}),
        "osrm": (f"{settings.OSRM_BASE_URL}/route/v1/driving/-104.99,39.74;-105.27,40.01", {"overview": "false"}),
        "open_meteo": (settings.OPEN_METEO_URL, {"latitude": 39.7, "longitude": -105.0, "hourly": "wind_speed_10m"}),
    }

    progress: dict[str, dict] = {name: {"stage": "dns"} for name in probes}

    def check(item):
        name, (url, params) = item
        host = urlsplit(url).hostname
        out = progress[name]
        started = time.monotonic()
        try:
            address = dns.resolve(host)
            out["stage"] = "tcp"
            out["dns_s"] = round(time.monotonic() - started, 2)
            out["address"] = address
            t = time.monotonic()
            socket.create_connection((address, 443), timeout=5).close()
            out["tcp_s"] = round(time.monotonic() - t, 2)
            out["stage"] = "http"
            t = time.monotonic()
            get_json(url, params, service=name, timeout=10)
            out.update(ok=True, http_s=round(time.monotonic() - t, 2), stage="done")
        except (OSError, UpstreamError) as exc:
            out.update(ok=False, error=f"{exc.__class__.__name__}: {exc}"[:200])
        return name, out

    pool = ThreadPoolExecutor(len(probes))
    futures = {name: pool.submit(check, (name, probe)) for name, probe in probes.items()}
    upstreams = {}
    deadline = time.monotonic() + 25
    for name, future in futures.items():
        try:
            upstreams[name] = future.result(timeout=max(0.1, deadline - time.monotonic()))[1]
        except TimeoutError:
            upstreams[name] = {**progress[name], "ok": False, "error": "no answer within 25 s"}
    pool.shutdown(wait=False)
    return Response({"status": "ok", "upstreams": upstreams})


@api_view(["GET"])
def geocode_search(request: Request) -> Response:
    query = request.query_params.get("q", "")[:200]
    return Response({"results": geocode.search(query)})


@api_view(["POST"])
def plan(request: Request) -> Response:
    ser = PlanRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data

    origin = geocode.resolve(data["origin"])
    destination = geocode.resolve(data["destination"])
    if geo.haversine_mi(origin["lat"], origin["lon"], destination["lat"], destination["lon"]) < 1:
        return Response({"error": "Origin and destination are the same place."}, status=400)

    routes, notes = get_routes((origin["lon"], origin["lat"]), (destination["lon"], destination["lat"]))
    results, wx_notes = planner.evaluate(
        routes, data["departure"], data["load_lb"], float(data["interval_mi"]), data["hos"]
    )
    best, ranking, reason, comparisons = planner.recommend(results)

    return Response(
        {
            "origin": origin,
            "destination": destination,
            "departure": data["departure"].isoformat(),
            "load_lb": data["load_lb"],
            "interval_mi": data["interval_mi"],
            "hos": data["hos"],
            "levels": list(RISK_LABELS.values()),
            "recommended": best.id,
            "ranking": [r.id for r in ranking],
            "reason": reason,
            "comparisons": comparisons,
            "notes": notes + wx_notes,
            "routes": [_route_json(r, r is best) for r in results],
        }
    )


def _route_json(r: planner.RouteResult, recommended: bool) -> dict:
    route = r.route
    # Display geometry only (ETAs use the full geometry): ~0.15 mi detail on short
    # trips, capped at ~3,000 points per route on cross-country ones.
    line = geo.thin(route.coords, route.cum_mi, max(0.15, route.distance_mi / 3000))
    return {
        "id": r.id,
        "recommended": recommended,
        "source": route.source,
        "via": route.summary,
        "distance_mi": round(route.distance_mi, 1),
        "drive_hours": round(route.drive_s / 3600, 2),
        "trip_hours": round(r.trip_s / 3600, 2),
        "arrival": r.arrival.isoformat(),
        "summary": {
            "miles_by_level": {k: round(v, 1) for k, v in r.miles_by_level.items()},
            "unknown_miles": round(r.unknown_miles, 1),
            "avg_risk": None if r.avg_risk is None else round(r.avg_risk, 3),
            "max_risk": None if r.max_risk is None else int(r.max_risk),
        },
        "geometry": [[round(lon, 5), round(lat, 5)] for lon, lat in line],
        # Coarse samples the client sends back to /api/heatmap (keeps it stateless).
        "corridor": [[round(lon, 3), round(lat, 3)] for lon, lat in geo.resample(route.coords, route.cum_mi, 5.0)],
        "stops": [_stop_json(r, s) for s in r.stops],
        "checkpoints": [_checkpoint_json(cp) for cp in r.checkpoints],
    }


def _stop_json(r: planner.RouteResult, stop) -> dict:
    mile = _mile_at_drive(r.route, stop.drive_s)
    lon, lat = geo.point_at(r.route.coords, r.route.cum_mi, mile)
    departure = r.arrival - timedelta(seconds=r.trip_s)
    return {
        "kind": stop.kind,
        "lon": round(lon, 5),
        "lat": round(lat, 5),
        "mile": round(mile, 1),
        "start": (departure + timedelta(seconds=stop.start_offset_s)).isoformat(),
        "hours": stop.duration_s / 3600,
    }


def _mile_at_drive(route, drive_s: float) -> float:
    """Mile marker reached after `drive_s` seconds of driving (inverse of the ETA curve)."""
    return geo.interpolate_along(route.cum_drive_s, route.cum_mi, drive_s)


def _checkpoint_json(cp: planner.Checkpoint) -> dict:
    out = {
        "mile": round(cp.mile, 1),
        "lat": round(cp.lat, 5),
        "lon": round(cp.lon, 5),
        "eta": cp.eta.isoformat(),
        "segment_miles": round(cp.seg_miles, 2),
        "weather": None,
        "risk": None,
    }
    if cp.conditions is not None and cp.assessment is not None:
        c, a = cp.conditions, cp.assessment
        out["weather"] = {
            "wind_mph": round(c.wind_mph, 1),
            "gust_mph": round(c.gust_mph, 1),
            "rain_in_hr": round(c.rain_in_hr, 3),
            "snow_in_hr": round(c.snow_in_hr, 3),
        }
        out["risk"] = int(a.risk)
        out["components"] = {"wind": int(a.wind), "rain": int(a.rain), "snow": int(a.snow)}
        out["drivers"] = list(a.drivers)
        out["load_rule"] = a.load_rule_applied
    return out


@api_view(["POST"])
def heatmap(request: Request) -> Response:
    ser = HeatmapRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data
    lines = [[(float(lon), float(lat)) for lon, lat in line] for line in data["routes"]]
    return Response(planner.heatmap(lines, data["departure"], data["load_lb"]))


def index(request) -> HttpResponse:
    """Serve the built React app (frontend/dist/index.html)."""
    path = Path(settings.FRONTEND_DIST) / "index.html"
    if not path.exists():
        return HttpResponse(
            "Frontend not built. Run `npm run build` in frontend/, or use the Vite dev server on :5173.",
            content_type="text/plain",
            status=503,
        )
    return HttpResponse(path.read_text(encoding="utf-8"))
