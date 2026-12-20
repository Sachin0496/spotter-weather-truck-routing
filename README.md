# Weather-aware truck routing

A React + Django web app that helps a truck driver choose the safest route by
**weather, load weight and travel time**. Enter an origin, a destination, a
departure time and the load weight. The app:

- builds **3 route options** from a routing API;
- samples the forecast every **10, 25 or 50 miles**, at the time the truck is
  **expected to reach** each checkpoint (including legally required rest stops);
- rates every checkpoint with the assessment's **risk and load rules**;
- **recommends** the route with the fewest Severe miles, then fewest High miles,
  then lowest average risk, then shortest travel time, and says why;
- shows the routes, checkpoints, risk levels, ETAs and route summaries on a map;
- shows a **weather heatmap along the trip corridor** with a **0–48 hour slider**
  (risk, wind, rain or snow), with the truck's position at the chosen hour.

![Denver to Salt Lake City: recommended route coloured by checkpoint risk, alternatives in grey, snow forecast heatmap with the 0–48 h slider](docs/screenshot.png)

**Live app:** https://spotter-weather-truck-routing-9nnw.onrender.com · **Walkthrough:** _add the Loom link here_

> The live app is on Render's free tier, which sleeps after 15 minutes idle. The
> first request after that takes about a minute to wake it; later requests are fast.

No API keys are needed: routing, geocoding, weather and map tiles all use free
public services (OSRM, Photon with Open-Meteo's geocoder as a fallback,
Open-Meteo, OpenFreeMap).

---

## Quick start

Requires Python 3.12+ and Node 20+.

```bash
# 1. API (Django) on :8000
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python manage.py runserver

# 2. Web app (Vite + React) on :5173, proxying /api to :8000
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and try one of the example trips.

To run it the way it runs in production (Django serves the built React app):

```bash
cd frontend && npm run build
cd ../backend && DJANGO_DEBUG=0 gunicorn config.wsgi:application --threads 8
# → http://localhost:8000
```

### Tests

```bash
cd backend && pytest            # 90 tests: risk table, load rules, HOS, ETAs, ranking, routing fallback, API
cd frontend && npm test         # geometry, truck position over time, severity scale
cd backend && ruff check .      # lint
```

---

## How it works

### 1. Three routes

The public [OSRM](https://project-osrm.org/) server is asked for alternatives
(`alternatives=3`). It often returns only one or two, so when it does, the
backend asks for extra routes **forced through a via point** placed to either
side of the straight origin→destination line (6 candidates, fetched in
parallel). A candidate is kept only if it is:

- **distinct**: at most 75% of it lies within 1.5 mi of a route already chosen;
- **not an absurd detour**: at most 1.35× the fastest driving time;
- **not a spur**: it doesn't drive to the via point and back the same way.

If nothing passes, the limits are relaxed once (92% overlap, 1.6× time). If a
trip truly has no third option, the app says so instead of inventing one.
Routes are lettered A, B, C from fastest to slowest.

`backend/routing/services/routing.py`

### 2. Checkpoints and ETAs

Checkpoints sit at mile 0, every _N_ miles (10/25/50, the user's choice), and at
the destination. A last stretch shorter than a quarter interval merges into the
destination. Each checkpoint **stands for the road half-way to its neighbours**,
so the miles per risk level of a route add up exactly to its length.

The ETA at each checkpoint comes from OSRM's per-segment durations along the
full-resolution route geometry, with two truck adjustments:

- **Speed cap:** OSRM's public server only has a car profile, so no segment may
  be driven faster than **65 mph**.
- **Hours of service** (on by default, a toggle in the form): FMCSA rules for
  property-carrying drivers, i.e. a **30-min break after 8 h of driving** and a
  **10-h rest after 11 h**. A 30-hour drive therefore arrives about two days
  later, and the forecast used for later checkpoints is for those later hours.
  The breaks are drawn on the map. (The 14-hour duty window and the weekly
  60/70-hour limit are not modelled.)

`backend/routing/services/planner.py`, `backend/routing/services/hos.py`

### 3. Weather at the ETA

[Open-Meteo](https://open-meteo.com/) hourly forecast, requested in mph and
inches: `wind_speed_10m`, `wind_gusts_10m`, `rain + showers`, `snowfall`.

- **Wind** is an instantaneous value, so it is **linearly interpolated** between
  the two hours around the ETA.
- **Rain and snow** are per-hour totals that Open-Meteo stamps at the **end** of
  the hour, so a truck passing at 13:20 gets the 13:00–14:00 total. That total is
  the in/hr rate the risk table expects.
- Rules use the **sustained** wind speed, as the table does. Gusts are shown for
  context.
- Points are **snapped to a 0.1° grid** before fetching (about 7 mi, close to
  the forecast models' own resolution). Nearby checkpoints and overlapping
  routes then share one forecast. All points are fetched in a few batched
  requests and cached for 30 minutes. On very long trips the grid coarsens
  automatically to stay within the free tier's per-minute limit.
- A checkpoint with no forecast (beyond the 16-day horizon, or the provider
  failed) is reported as **"no forecast"**. It is never silently counted as Low,
  and the route summary shows those miles separately.

`backend/routing/services/weather.py`

### 4. Risk rules

Straight from the brief (`backend/routing/services/risk.py`):

| Condition | Low       | Moderate  | High      | Severe    | No Travel |
| --------- | --------- | --------- | --------- | --------- | --------- |
| Wind      | <25 mph   | 25–34     | 35–44     | 45–54     | ≥55 mph   |
| Rain      | <0.10 in/hr | 0.10–0.25 | 0.25–0.50 | 0.50–1.00 | >1.00   |
| Snow      | <0.5 in/hr | 0.5–1.0  | 1.0–2.0   | 2.0–3.0   | >3.0      |

Load rules: ≥55 mph is **No Travel** for any load; 45–54 mph with **>30,000 lb**
is **No Travel**; 35–44 mph with **>40,000 lb** is **Severe**.

A checkpoint's level is the **worst** of its wind (after the load rules), rain
and snow levels. The UI names the condition(s) responsible and flags when the
load rule raised the level (⚖).

**Boundaries:** where the table's ranges share an endpoint (rain 0.25 is in both
"0.10–0.25" and "0.25–0.50"), the higher level applies. The exception is the
top of the table, which says ">1.00" and ">3.0", so exactly 1.00 in/hr of rain
and 3.0 in/hr of snow are Severe. "Exactly 30,000 lb" is not ">30,000 lb". Every
boundary has a test.

### 5. Recommendation

Routes are ranked lexicographically, exactly in the brief's order:

0. fewest **No Travel** miles (added first: a No Travel mile is worse than a Severe one),
1. fewest **Severe** miles,
2. fewest **High** miles,
3. lowest **average risk** (distance-weighted mean of the 0–4 levels),
4. shortest **travel time** (door to door, including HOS stops).

Miles are compared to 0.1 mi and average risk to 0.01, so floating-point noise
never decides a ranking. The UI explains the result against **every** other
route, naming the first criterion that separates them, e.g.
"Lower average risk than Route A (0.02 vs 0.12); shorter travel time than
Route C (10h 15m vs 22h 49m)". If even the best route has No Travel miles, a
warning suggests a later departure and points at the forecast slider.

### 6. Corridor heatmap and the 0–48 h slider

- **Grid:** cells within 35 mi of any route. The grid is regular in longitude and
  in **Web Mercator y**, the map's own projection, so a single image stretched
  over its bounds lines up exactly with the basemap. Cell size adapts so a trip
  of any length stays at or under 300 forecast points.
- **Data:** each of the 49 slider positions is relative to the exact departure
  time. For a 12:45 departure, +1 h shows the truck and forecast at 13:45.
  Wind is interpolated at that time, and rain and snow use the 13:00–14:00
  totals. At 13:00 the heatmap also uses the 13:00–14:00 totals. The backend
  returns these values and the **load-aware risk level** for each cell
  (`POST /api/heatmap`, about 200 KB for a long trip).
- **Rendering:** the browser bilinearly interpolates the **values** (not colours)
  onto a 6× upsampled canvas, colours them on the same green→purple ramp as the
  risk levels, and fades the corridor edge. Raw wind/rain/snow values are placed
  on that ramp by the risk thresholds, so a colour means the same thing in every
  layer. The legend shows the thresholds.
- **Smoothness:** each (layer, hour) image is rendered once and cached, and the
  remaining hours are pre-rendered in idle time. Dragging the slider or pressing
  ▶ only swaps the image on an existing MapLibre image source. Nothing is
  re-tiled or rebuilt, and route, checkpoint and selection changes are
  `setData`/filter updates on layers created once.
- The slider also moves a **truck marker** to where the selected route puts the
  truck at that hour (it stays parked during HOS stops).
- The heatmap is requested **after** the routes, so routes appear first.

`backend/routing/services/planner.py` (`corridor_grid`, `heatmap`),
`frontend/src/heatmap.ts`, `frontend/src/components/MapView.tsx`

---

## API

All endpoints return JSON. Errors are `{"error": "…"}`, plus `"fields"` for
validation errors.

### `POST /api/plan`

```json
{
  "origin": "Denver, CO",
  "destination": { "lat": 40.7608, "lon": -111.891, "label": "Salt Lake City, UT" },
  "departure": "2026-12-16T08:00:00-07:00",
  "load_lb": 42000,
  "interval_mi": 25,
  "hos": true
}
```

- A place is free text, `"lat, lon"`, or `{lat, lon, label}`.
- `departure` must include a timezone offset and be within the next 7 days.
- `interval_mi` is one of 10, 25 or 50.

The response includes `recommended`, `ranking`, `reason`, `comparisons`, `notes`
and, for each route: `distance_mi`, `drive_hours`, `trip_hours`, `arrival`,
`summary.miles_by_level` (low … no_travel), `unknown_miles`, `avg_risk`,
`max_risk`, the display `geometry`, HOS `stops`, and `checkpoints`. Each
checkpoint carries its `mile`, `eta`, `weather` (`wind_mph`, `gust_mph`,
`rain_in_hr`, `snow_in_hr`), overall `risk` (0–4), per-condition `components`,
`drivers` and `load_rule`.

### `POST /api/heatmap`

Body: `{ "routes": [[[lon, lat], …], …], "departure": "…", "load_lb": 42000 }`.
The `routes` are the plan's `corridor` samples. This keeps the endpoint
stateless, so it works on serverless hosting. The response is the grid `bounds`,
`cols`, `rows`, 49 `hours`, and `cells` with `risk`, `wind`, `rain` and `snow`
arrays.

### `GET /api/geocode?q=…` · `GET /api/health`

Place suggestions (Photon / OpenStreetMap, biased to the US; Open-Meteo's
geocoder when Photon is unreachable), and a liveness check.
`/api/health?deep=1` also checks that each upstream provider answers, with DNS,
TCP and HTTP timings.

---

## Deployment

The app runs as **one service**: Django serves the API and the built React app.
WhiteNoise serves the built files with immutable caching and pre-compressed
brotli/gzip, and API JSON is gzipped.

- **Docker** (Render, Railway, Fly.io, Koyeb…): `docker build -t truck-routing . && docker run -p 8000:8000 truck-routing`.
  Set `DJANGO_SECRET_KEY`, and `DJANGO_ALLOWED_HOSTS` if the host is not `*.onrender.com` or `*.vercel.app`.
- **Render** (how the live app runs): New → Web Service → the public repo →
  Docker runtime, Free plan, health check path `/api/health`. Set
  `DJANGO_SECRET_KEY` and `UPSTREAM_HOST_OVERRIDES=api.open-meteo.com=188.40.99.226`.
  Two quirks of Render's network, both handled:
  - Photon refuses connections from Render, so place search falls back to
    Open-Meteo's geocoder.
  - Open-Meteo's nearest server to Render's Oregon region accepts connections
    and never replies. The override pins `api.open-meteo.com` to its European
    server; TLS still verifies the real host name. `/api/health?deep=1` shows
    whether each provider answers.
- **Vercel**: `vercel deploy`. `vercel.json` builds the frontend as static files
  and runs Django as a Python function (`api/index.py`) for `/api/*`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_DEBUG` | `1` locally, `0` in Docker/Vercel | debug mode |
| `DJANGO_SECRET_KEY` | dev key | set in production |
| `DJANGO_ALLOWED_HOSTS` | localhost, `.vercel.app`, `.onrender.com` | comma-separated |
| `OSRM_BASE_URL` | public demo server | point at your own OSRM for speed and truck profiles |
| `OPEN_METEO_API_KEY` | none | commercial Open-Meteo key, raises rate limits |
| `UPSTREAM_HOST_OVERRIDES` | none | pin hosts to addresses, e.g. `api.open-meteo.com=188.40.99.226` (see below) |

---

## Assumptions and limitations

- **Routing uses a car profile.** The free OSRM server has no truck profile, so
  truck restrictions (low bridges, weight limits, hazmat) are not modelled.
  Speeds are capped at 65 mph. A self-hosted OSRM/Valhalla with a truck profile
  can be plugged in through `OSRM_BASE_URL`.
- **The public OSRM server is shared.** A new plan usually takes 3–12 s
  end to end, but the demo server sometimes takes up to a minute. The app uses
  generous timeouts, caches routes for an hour and tells the user when it is
  waiting.
- **Forecasts:** departures are limited to the next 7 days, and stretches past
  Open-Meteo's 16-day horizon are reported as unrated. Checkpoint weather is for
  the snapped grid point (≤ about 4 mi away, coarser on very long trips).
- **Hours of service** are simplified as described above.
- Times are shown in the viewer's local time zone, and the API returns UTC.

## Project layout

```
backend/
  config/                 Django settings and URLs
  routing/
    services/
      routing.py          OSRM client, via-point alternatives, truck speed cap
      weather.py          Open-Meteo batching, caching, time interpolation
      risk.py             risk table and load rules
      hos.py              hours-of-service clock
      planner.py          checkpoints, ETAs, route summaries, ranking, heatmap grid
      geocode.py, geo.py, upstream.py
    serializers.py, views.py
    tests/                pytest suite
frontend/src/
  App.tsx                 state and data flow
  components/             MapView, TripForm, RouteCards, CheckpointList, HeatmapControls
  heatmap.ts              grid → interpolated, cached images
  routeGeo.ts, risk.ts, format.ts, api.ts
api/index.py, vercel.json Vercel entry
Dockerfile                single-container build
```
