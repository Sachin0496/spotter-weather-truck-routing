import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, type Checkpoint, type HeatCell, type Heatmap, type Place, type Plan } from "./api";
import { CheckpointList } from "./components/CheckpointList";
import { HeatmapControls } from "./components/HeatmapControls";
import { MapView } from "./components/MapView";
import { Recommendation, RouteCards } from "./components/RouteCards";
import { TripForm, type FormState } from "./components/TripForm";
import { defaultDeparture, toLocalInput } from "./format";
import { HeatmapRenderer } from "./heatmap";
import type { Metric } from "./risk";
import { measure, mileAtTime, pointAt } from "./routeGeo";

const EXAMPLES: { label: string; origin: Place; destination: Place }[] = [
  {
    label: "Denver → Salt Lake City",
    origin: { label: "Denver, Colorado", lat: 39.7392, lon: -104.9903 },
    destination: { label: "Salt Lake City, Utah", lat: 40.7608, lon: -111.891 },
  },
  {
    label: "Chicago → Houston",
    origin: { label: "Chicago, Illinois", lat: 41.8781, lon: -87.6298 },
    destination: { label: "Houston, Texas", lat: 29.7604, lon: -95.3698 },
  },
  {
    label: "Seattle → Boise",
    origin: { label: "Seattle, Washington", lat: 47.6062, lon: -122.3321 },
    destination: { label: "Boise, Idaho", lat: 43.615, lon: -116.2023 },
  },
];

function initialForm(): FormState {
  const q = new URLSearchParams(window.location.search);
  const place = (prefix: string): Place | null => {
    const lat = Number(q.get(`${prefix}lat`));
    const lon = Number(q.get(`${prefix}lon`));
    const label = q.get(prefix);
    return label && Number.isFinite(lat) && Number.isFinite(lon) && q.has(`${prefix}lat`) ? { label, lat, lon } : null;
  };
  const origin = place("from");
  const destination = place("to");
  const interval = Number(q.get("every"));
  return {
    origin,
    originText: origin?.label ?? "",
    destination,
    destinationText: destination?.label ?? "",
    departure: toLocalInput(defaultDeparture()),
    loadLb: q.get("load") ?? "35000",
    interval: interval === 10 || interval === 50 ? interval : 25,
    hos: q.get("hos") !== "0",
  };
}

function syncUrl(form: FormState) {
  const q = new URLSearchParams();
  if (form.origin) q.set("from", form.origin.label), q.set("fromlat", String(form.origin.lat)), q.set("fromlon", String(form.origin.lon));
  if (form.destination)
    q.set("to", form.destination.label), q.set("tolat", String(form.destination.lat)), q.set("tolon", String(form.destination.lon));
  q.set("load", form.loadLb);
  q.set("every", String(form.interval));
  if (!form.hos) q.set("hos", "0");
  window.history.replaceState(null, "", `?${q}`);
}

/** After a few seconds, explain the wait (the free routing server is shared). */
function SlowHint() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setShow(true), 5000);
    return () => clearTimeout(t);
  }, []);
  return show ? (
    <p className="note" role="status">
      Still working. Long trips can take up to a minute while the free public routing server builds three routes.
    </p>
  ) : null;
}

export default function App() {
  const [form, setForm] = useState<FormState>(initialForm);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [heatData, setHeatData] = useState<Heatmap | null>(null);
  const [heatLoading, setHeatLoading] = useState(false);
  const [heatError, setHeatError] = useState<string | null>(null);
  const [heatVisible, setHeatVisible] = useState(true);
  const [metric, setMetric] = useState<Metric>("risk");
  const [hour, setHour] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [hoverCell, setHoverCell] = useState<HeatCell | null>(null);
  const [highlight, setHighlight] = useState<Checkpoint | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const patchForm = useCallback((patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch })), []);

  const submit = useCallback(
    async (f: FormState = form) => {
      const origin = f.origin ?? f.originText.trim();
      const destination = f.destination ?? f.destinationText.trim();
      const load = Number(f.loadLb);
      if (!origin || !destination) return setError("Enter an origin and a destination.");
      if (!Number.isFinite(load) || load < 0) return setError("Enter the load weight in pounds.");
      const dep = new Date(f.departure);
      if (Number.isNaN(dep.getTime())) return setError("Enter a departure date and time.");

      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setLoading(true);
      setError(null);
      setPlaying(false);
      try {
        const p = await api.plan(
          { origin, destination, departure: dep.toISOString(), load_lb: load, interval_mi: f.interval, hos: f.hos },
          ctrl.signal,
        );
        setPlan(p);
        setSelectedId(p.recommended);
        setHour(0);
        const resolved = { ...f, origin: p.origin, originText: p.origin.label, destination: p.destination, destinationText: p.destination.label };
        setForm(resolved);
        syncUrl(resolved);
      } catch (err) {
        if ((err as Error).name !== "AbortError") setError(err instanceof ApiError ? err.message : "Something went wrong.");
      } finally {
        if (abortRef.current === ctrl) setLoading(false);
      }
    },
    [form],
  );

  // Auto-run a shared link (?from=…&to=…) once on load.
  const autoRan = useRef(false);
  useEffect(() => {
    if (!autoRan.current && form.origin && form.destination) {
      autoRan.current = true;
      submit(form);
    }
  }, [form, submit]);

  // The corridor heatmap loads after the routes, so routes show up first.
  useEffect(() => {
    if (!plan) return;
    const ctrl = new AbortController();
    setHeatData(null);
    setHeatError(null);
    setHeatLoading(true);
    api
      .heatmap(plan, ctrl.signal)
      .then(setHeatData)
      .catch((err) => {
        if ((err as Error).name !== "AbortError") setHeatError(err instanceof ApiError ? err.message : "Forecast unavailable.");
      })
      .finally(() => setHeatLoading(false));
    return () => ctrl.abort();
  }, [plan]);

  const renderer = useMemo(() => (heatData ? new HeatmapRenderer(heatData) : null), [heatData]);
  useEffect(() => (renderer ? renderer.warm(metric, hour) : undefined), [renderer, metric]);

  const selected = plan?.routes.find((r) => r.id === selectedId) ?? plan?.routes[0] ?? null;
  const line = useMemo(() => (selected ? measure(selected) : null), [selected]);

  const truck = useMemo(() => {
    if (!selected || !line || !heatData) return null;
    const t = Date.parse(heatData.hours[hour]);
    const dep = Date.parse(plan!.departure);
    const mile = t < dep ? (hour === 0 ? 0 : null) : mileAtTime(selected, t);
    return mile == null ? null : { mile, at: pointAt(line, mile) };
  }, [selected, line, heatData, hour, plan]);

  const onHour = useCallback((h: number) => setHour(h), []);
  const onPlaying = useCallback((p: boolean) => setPlaying(p), []);

  return (
    <div className="app">
      <aside className="panel">
        <header className="brand">
          <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden>
            <rect width="32" height="32" rx="7" fill="#0f3d4c" />
            <path d="M6 21h3l2-6h7l3 6h5" fill="none" stroke="#f2b134" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
            <circle cx="11" cy="23" r="2.2" fill="#fff" />
            <circle cx="22" cy="23" r="2.2" fill="#fff" />
          </svg>
          <div>
            <h1>Weather-aware truck routing</h1>
            <p className="muted">Three routes, forecast at your ETA at every checkpoint, ranked for safety.</p>
          </div>
        </header>

        <TripForm form={form} onChange={patchForm} onSubmit={() => submit()} loading={loading} />

        {!plan && !loading && (
          <div className="examples">
            <span className="muted">Try:</span>
            {EXAMPLES.map((ex) => (
              <button
                key={ex.label}
                type="button"
                className="link"
                onClick={() => {
                  const f = { ...form, origin: ex.origin, originText: ex.origin.label, destination: ex.destination, destinationText: ex.destination.label };
                  setForm(f);
                  submit(f);
                }}
              >
                {ex.label}
              </button>
            ))}
          </div>
        )}

        {loading && <SlowHint />}

        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}

        {plan && selected && (
          <div className={loading ? "results stale" : "results"}>
            <Recommendation plan={plan} />
            <RouteCards plan={plan} selectedId={selected.id} onSelect={setSelectedId} />
            <CheckpointList route={selected} onHover={setHighlight} />
            <p className="fineprint">
              Routing: OSRM (car profile, capped at 65 mph for a truck). Weather: Open-Meteo hourly forecast at each checkpoint's
              ETA. Risk thresholds and load rules from the brief; ranking by fewest No Travel → Severe → High miles → lowest
              average risk → shortest time.
            </p>
          </div>
        )}
      </aside>

      <main className="map-wrap">
        <MapView
          plan={plan}
          selectedId={selected?.id ?? null}
          onSelect={setSelectedId}
          heat={renderer}
          heatVisible={heatVisible}
          metric={metric}
          hour={hour}
          truck={truck?.at ?? null}
          highlight={highlight}
          onHeatHover={setHoverCell}
        />
        {plan && (
          <HeatmapControls
            hours={heatData?.hours ?? null}
            hour={hour}
            onHour={onHour}
            metric={metric}
            onMetric={setMetric}
            visible={heatVisible}
            onVisible={setHeatVisible}
            playing={playing}
            onPlaying={onPlaying}
            loading={heatLoading}
            error={heatError}
            truckMile={truck?.mile ?? null}
            hover={hoverCell}
          />
        )}
      </main>
    </div>
  );
}
