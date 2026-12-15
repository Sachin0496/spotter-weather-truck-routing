import type { ExpressionSpecification } from "@maplibre/maplibre-gl-style-spec";
import type { Feature, FeatureCollection } from "geojson";
import {
  LngLatBounds,
  Map as MapLibreMap,
  NavigationControl,
  Popup,
  ScaleControl,
  type GeoJSONSource,
  type ImageSource,
  type MapLayerMouseEvent,
  setWorkerUrl,
} from "maplibre-gl";
// MapLibre looks for its worker next to its own module file, which doesn't
// exist once Vite bundles everything; build the worker separately instead.
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useRef, useState } from "react";
import type { Checkpoint, HeatCell, Plan, Stop } from "../api";
import { fmtDateTime, fmtDuration } from "../format";
import type { HeatmapRenderer } from "../heatmap";
import { RISK_COLORS, UNKNOWN_COLOR, riskLabel, type Metric } from "../risk";
import { checkpointSpans, measure, pointAt, slice } from "../routeGeo";

setWorkerUrl(workerUrl);

const STYLE_URL = "https://tiles.openfreemap.org/styles/positron";
const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };

// Paint expression: risk level (0–4, or -1 for "no forecast") → colour.
const RISK_COLOR_EXPR: ExpressionSpecification = [
  "match",
  ["get", "risk"],
  0, RISK_COLORS[0],
  1, RISK_COLORS[1],
  2, RISK_COLORS[2],
  3, RISK_COLORS[3],
  4, RISK_COLORS[4],
  UNKNOWN_COLOR,
];

interface Props {
  plan: Plan | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
  heat: HeatmapRenderer | null;
  heatVisible: boolean;
  metric: Metric;
  hour: number;
  truck: [number, number] | null;
  highlight: Checkpoint | null;
  onHeatHover: (cell: HeatCell | null) => void;
}

export function MapView(props: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [ready, setReady] = useState(false);
  const latest = useRef(props);
  latest.current = props;

  // --- create the map once ------------------------------------------------
  useEffect(() => {
    const map = new MapLibreMap({
      container: container.current!,
      style: STYLE_URL,
      center: [-96, 38.5],
      zoom: 3.6,
      attributionControl: { compact: true },
      fadeDuration: 0,
    });
    mapRef.current = map;
    map.addControl(new NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new ScaleControl({ unit: "imperial" }), "bottom-right");

    // Add our layers as soon as the basemap style is parsed. (The "load" event
    // waits for every basemap tile, so one slow tile would delay the routes.)
    let initialized = false;
    const init = () => {
      if (initialized || !map.isStyleLoaded()) return;
      initialized = true;
      for (const id of ["routes", "segments", "checkpoints", "stops", "truck", "highlight", "ends"]) {
        map.addSource(id, { type: "geojson", data: EMPTY });
      }
      map.addLayer({
        id: "routes-alt",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "selected"], false],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#5f6b7a", "line-width": 4, "line-opacity": 0.55 },
      });
      map.addLayer({
        id: "routes-hit", // wide invisible line so alternatives are easy to click
        type: "line",
        source: "routes",
        filter: ["==", ["get", "selected"], false],
        paint: { "line-color": "#000", "line-width": 16, "line-opacity": 0 },
      });
      map.addLayer({
        id: "routes-casing",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "selected"], true],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": 10 },
      });
      map.addLayer({
        id: "segments",
        type: "line",
        source: "segments",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": RISK_COLOR_EXPR, "line-width": 6 },
      });
      map.addLayer({
        id: "checkpoints",
        type: "circle",
        source: "checkpoints",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, 3.5, 9, 7],
          "circle-color": RISK_COLOR_EXPR,
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 1.5,
        },
      });
      map.addLayer({
        id: "stops",
        type: "circle",
        source: "stops",
        paint: {
          "circle-radius": 7,
          "circle-color": "#0f3d4c",
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 2,
        },
      });
      map.addLayer({
        id: "stops-label",
        type: "symbol",
        source: "stops",
        layout: { "text-field": ["get", "label"], "text-size": 9, "text-font": ["Noto Sans Bold"], "text-allow-overlap": true },
        paint: { "text-color": "#fff" },
      });
      map.addLayer({
        id: "highlight",
        type: "circle",
        source: "highlight",
        paint: { "circle-radius": 12, "circle-color": "transparent", "circle-stroke-color": "#0f3d4c", "circle-stroke-width": 3 },
      });
      map.addLayer({
        id: "ends",
        type: "circle",
        source: "ends",
        paint: {
          "circle-radius": 8,
          "circle-color": ["match", ["get", "kind"], "origin", "#0f3d4c", "#f2b134"],
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 3,
        },
      });
      map.addLayer({
        id: "truck-halo",
        type: "circle",
        source: "truck",
        paint: { "circle-radius": 16, "circle-color": "#0f3d4c", "circle-opacity": 0.18 },
      });
      map.addLayer({
        id: "truck",
        type: "circle",
        source: "truck",
        paint: { "circle-radius": 7, "circle-color": "#0f3d4c", "circle-stroke-color": "#f2b134", "circle-stroke-width": 3 },
      });
      setReady(true);
    };
    map.on("styledata", init);
    map.on("load", init);

    // Hover popups for checkpoints and stops; heat readout elsewhere.
    const popup = new Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: "280px" });
    const onMove = (e: MapLayerMouseEvent) => {
      if (!initialized) return;
      const f = map.queryRenderedFeatures(e.point, { layers: ["checkpoints", "stops", "routes-hit"] })[0];
      map.getCanvas().style.cursor = f ? "pointer" : "";
      if (f?.layer.id === "checkpoints") {
        popup.setLngLat(e.lngLat).setHTML(checkpointHtml(JSON.parse(f.properties.cp as string))).addTo(map);
      } else if (f?.layer.id === "stops") {
        popup.setLngLat(e.lngLat).setHTML(stopHtml(JSON.parse(f.properties.stop as string))).addTo(map);
      } else if (f?.layer.id === "routes-hit") {
        popup.setLngLat(e.lngLat).setHTML(`<b>Route ${f.properties.id}</b> · click to select`).addTo(map);
      } else {
        popup.remove();
      }
      const heat = latest.current.heat;
      latest.current.onHeatHover(heat && latest.current.heatVisible ? heat.cellAt(e.lngLat.lng, e.lngLat.lat) : null);
    };
    map.on("mousemove", onMove);
    map.on("mouseout", () => {
      popup.remove();
      latest.current.onHeatHover(null);
    });
    map.on("click", "routes-hit", (e: MapLayerMouseEvent) => {
      const id = e.features?.[0]?.properties?.id;
      if (id) latest.current.onSelect(id);
    });

    return () => map.remove();
  }, []);

  // --- plan data (once per plan) ------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const plan = props.plan;
    const set = (id: string, data: FeatureCollection) => (map.getSource(id) as GeoJSONSource).setData(data);
    if (!plan) {
      for (const id of ["routes", "segments", "checkpoints", "stops", "ends"]) set(id, EMPTY);
      return;
    }
    const bounds = new LngLatBounds();
    for (const r of plan.routes) for (const c of r.geometry) bounds.extend(c);
    const narrow = map.getContainer().clientWidth < 640;
    map.fitBounds(bounds, {
      padding: narrow ? { top: 30, bottom: 170, left: 25, right: 25 } : { top: 60, bottom: 200, left: 60, right: 70 },
      duration: 700,
    });
    set("ends", {
      type: "FeatureCollection",
      features: [
        point([plan.origin.lon, plan.origin.lat], { kind: "origin" }),
        point([plan.destination.lon, plan.destination.lat], { kind: "destination" }),
      ],
    });
  }, [props.plan, ready]);

  // --- selected route -------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    const plan = props.plan;
    if (!map || !ready || !plan) return;
    const set = (id: string, data: FeatureCollection) => (map.getSource(id) as GeoJSONSource).setData(data);
    const sel = plan.routes.find((r) => r.id === props.selectedId) ?? plan.routes[0];

    set("routes", {
      type: "FeatureCollection",
      features: plan.routes.map((r) => ({
        type: "Feature",
        properties: { id: r.id, selected: r.id === sel.id },
        geometry: { type: "LineString", coordinates: r.geometry },
      })),
    });
    const line = measure(sel);
    const spans = checkpointSpans(sel.checkpoints, sel.distance_mi);
    set("segments", {
      type: "FeatureCollection",
      features: sel.checkpoints.map((cp, i) => ({
        type: "Feature",
        properties: { risk: cp.risk ?? -1 },
        geometry: { type: "LineString", coordinates: slice(line, spans[i][0], spans[i][1]) },
      })),
    });
    set("checkpoints", {
      type: "FeatureCollection",
      features: sel.checkpoints.map((cp) =>
        point(pointAt(line, cp.mile), { risk: cp.risk ?? -1, cp: JSON.stringify({ ...cp, route: sel.id }) }),
      ),
    });
    set("stops", {
      type: "FeatureCollection",
      features: sel.stops.map((s) =>
        point(pointAt(line, s.mile), { label: s.kind === "rest" ? "Z" : "B", stop: JSON.stringify(s) }),
      ),
    });
  }, [props.plan, props.selectedId, ready]);

  // --- heatmap image --------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    if (map.getLayer("heat")) map.removeLayer("heat");
    if (map.getSource("heat")) map.removeSource("heat");
    const heat = props.heat;
    if (!heat) return;
    map.addSource("heat", {
      type: "image",
      url: heat.image(latest.current.metric, latest.current.hour),
      coordinates: heat.coordinates,
    });
    // Under the roads/labels of the basemap would hide it; under our routes keeps routes readable.
    map.addLayer(
      {
        id: "heat",
        type: "raster",
        source: "heat",
        paint: { "raster-opacity": 0.85, "raster-resampling": "linear", "raster-fade-duration": 0 },
        layout: { visibility: latest.current.heatVisible ? "visible" : "none" },
      },
      "routes-alt",
    );
  }, [props.heat, ready]);

  useEffect(() => {
    const map = mapRef.current;
    const heat = props.heat;
    if (!map || !ready || !heat) return;
    (map.getSource("heat") as ImageSource | undefined)?.updateImage({
      url: heat.image(props.metric, props.hour),
      coordinates: heat.coordinates,
    });
  }, [props.heat, props.metric, props.hour, ready]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !map.getLayer("heat")) return;
    map.setLayoutProperty("heat", "visibility", props.heatVisible ? "visible" : "none");
  }, [props.heatVisible, props.heat, ready]);

  // --- truck position and list highlight -------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource("truck") as GeoJSONSource).setData(
      props.truck ? { type: "FeatureCollection", features: [point(props.truck, {})] } : EMPTY,
    );
  }, [props.truck, ready]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const h = props.highlight;
    (map.getSource("highlight") as GeoJSONSource).setData(
      h ? { type: "FeatureCollection", features: [point([h.lon, h.lat], {})] } : EMPTY,
    );
  }, [props.highlight, ready]);

  return <div ref={container} className="map" role="region" aria-label="Route map" />;
}

function point(coordinates: [number, number], properties: Record<string, unknown>): Feature {
  return { type: "Feature", properties, geometry: { type: "Point", coordinates } };
}

function checkpointHtml(cp: Checkpoint & { route: string }): string {
  const color = cp.risk == null ? UNKNOWN_COLOR : RISK_COLORS[cp.risk];
  const w = cp.weather;
  const rows = w
    ? `<tr><th>Wind</th><td>${w.wind_mph.toFixed(0)} mph <span class="muted">(gusts ${w.gust_mph.toFixed(0)})</span></td></tr>
       <tr><th>Rain</th><td>${w.rain_in_hr.toFixed(2)} in/hr</td></tr>
       <tr><th>Snow</th><td>${w.snow_in_hr.toFixed(2)} in/hr</td></tr>`
    : `<tr><td colspan="2" class="muted">No forecast for this time</td></tr>`;
  const why = cp.drivers?.length ? `<div class="muted">Driven by ${cp.drivers.join(" + ")}</div>` : "";
  const load = cp.load_rule ? `<div class="muted">Raised by the load-weight rule</div>` : "";
  return `<div class="pop">
    <div class="pop-head"><span class="pill" style="background:${color}">${riskLabel(cp.risk)}</span>
    <b>Route ${cp.route} · mile ${cp.mile.toFixed(0)}</b></div>
    <div class="muted">ETA ${fmtDateTime(cp.eta)}</div>
    <table>${rows}</table>${why}${load}</div>`;
}

function stopHtml(s: Stop): string {
  const title = s.kind === "rest" ? "10-hour rest (HOS)" : "30-minute break (HOS)";
  return `<div class="pop"><b>${title}</b><div class="muted">Mile ${s.mile.toFixed(0)} · from ${fmtDateTime(
    s.start,
  )} for ${fmtDuration(s.hours)}</div></div>`;
}
