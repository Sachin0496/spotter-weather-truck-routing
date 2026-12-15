# Loom walkthrough script (about 7 minutes)

Have the hosted app open, the repo in an editor, and a fresh tab ready. Run the
Denver → Salt Lake City trip once before recording so the cache is warm.

## 0:00 Intro (30 s)
"This is a React + Django app that picks the safest truck route by weather, load
weight and travel time. I'll show it working, then the logic behind routes,
weather, risk and the recommendation, then how the map and heatmap stay smooth."

## 0:30 Demo: plan a trip (1 min 30 s)
1. Type **Denver** in Origin and show the suggestions. Pick Salt Lake City as the destination.
2. Departure: tomorrow morning. Load: click **45k lb**. "That's over both load
   thresholds, 30k and 40k, so wind rules escalate."
3. Weather every **25 mi**, HOS on. Click **Find the safest route**.
4. Point at the **recommendation box**: the route letter, distance, time, arrival,
   and the reasons against each other route, which name the deciding criterion.
5. Route cards: the coloured bar is miles per risk level. Then Severe+, High,
   average risk, worst level, drive time, HOS stops and arrival.

## 2:00 Demo: map and checkpoints (1 min)
- The selected route is coloured by checkpoint risk, and the alternatives are
  grey. **Click a grey route** to select it.
- Hover a checkpoint: ETA, wind with gusts, rain, snow, the level, what caused
  it, and the ⚖ mark when the load rule raised it.
- The HOS markers: B is a 30-minute break, Z is a 10-hour rest.
- The checkpoint table: hover a row and it's ringed on the map. Turn on
  "Moderate or worse only."
- Switch to **10 mi** and re-plan to show it's quick (forecasts are cached).

## 3:00 Demo: heatmap and slider (1 min)
- The corridor forecast covers about 35 miles around every route. Switch between
  Risk, Wind, Rain and Snow. "It's one colour scale. Raw values sit on it by the
  risk thresholds, so red always means Severe."
- Drag the slider from 0 to 48 h, then press ▶. "The truck marker moves to where
  the selected route puts the truck at that hour, and it stays parked during rest
  stops."
- Hover the heatmap for the exact values in a cell.

## 4:00 Code: routes and ETAs (1 min)
- `routing.py`: OSRM `alternatives=3`. When it returns fewer than 3, extra routes
  are forced through via points to either side. Each is kept only if it's
  distinct (overlap ≤ 75%), not a big detour (≤ 1.35× time) and not a spur.
- `planner.py`, `build_checkpoints`: checkpoints every N miles. Each one covers
  half the road to its neighbours, so the miles add up exactly.
- The ETA uses OSRM's per-segment durations, capped at 65 mph for a truck, and
  then `hos.clock_offset` adds the 30-minute break and 10-hour rest.

## 5:00 Code: weather, risk, recommendation (1 min 15 s)
- `weather.py`: Open-Meteo hourly in mph and inches. Wind is interpolated between
  hours. Precipitation uses the hour that contains the ETA, because Open-Meteo
  stamps totals at the end of the hour. Points snap to a 0.1° grid, so nearby
  checkpoints share one forecast, fetched in batches and cached.
- `risk.py`: the table and load rules, with boundary choices documented. Show
  `test_risk.py` covering every edge (exactly 30,000 lb, 1.00 in/hr…).
- `planner.recommend`: lexicographic ranking in the brief's order, with No
  Travel miles first. It's compared at 0.1 mi so float noise can't decide, and
  it produces the explanation against each route.

## 6:15 Code: map performance (30 s)
- `MapView.tsx`: layers are created once, and updates are `setData` or filters.
- `heatmap.ts`: the grid is in the map's Mercator projection, so one image fits.
  Values are interpolated, not colours. Each hour's image is cached and
  pre-rendered in idle time, so the slider only swaps an image.

## 6:45 Wrap-up (15 s)
"There are 90 backend tests plus frontend tests, run in CI on every push.
It's one container to deploy, and the README lists the assumptions: a car
profile capped at 65 mph, simplified HOS, and a 7-day departure window."
