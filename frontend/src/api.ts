// Types mirror the Django API responses (see backend/routing/views.py).

export type LngLat = [number, number];

export interface Place {
  label: string;
  lat: number;
  lon: number;
}

export interface Weather {
  wind_mph: number;
  gust_mph: number;
  rain_in_hr: number;
  snow_in_hr: number;
}

export interface Checkpoint {
  mile: number;
  lat: number;
  lon: number;
  eta: string;
  segment_miles: number;
  weather: Weather | null;
  risk: number | null; // 0 Low … 4 No Travel; null when no forecast
  components?: { wind: number; rain: number; snow: number };
  drivers?: string[];
  load_rule?: boolean;
}

export interface Stop {
  kind: "break" | "rest";
  lon: number;
  lat: number;
  mile: number;
  start: string;
  hours: number;
}

export type LevelKey = "low" | "moderate" | "high" | "severe" | "no_travel";

export interface RouteOption {
  id: string;
  recommended: boolean;
  source: "osrm" | "via";
  via: string;
  distance_mi: number;
  drive_hours: number;
  trip_hours: number;
  arrival: string;
  summary: {
    miles_by_level: Record<LevelKey, number>;
    unknown_miles: number;
    avg_risk: number | null;
    max_risk: number | null;
  };
  geometry: LngLat[];
  corridor: LngLat[];
  stops: Stop[];
  checkpoints: Checkpoint[];
}

export interface Plan {
  origin: Place;
  destination: Place;
  departure: string;
  load_lb: number;
  interval_mi: number;
  hos: boolean;
  levels: string[];
  recommended: string;
  ranking: string[];
  reason: string;
  comparisons: { route: string; criterion: string | null; text: string }[];
  notes: string[];
  routes: RouteOption[];
}

export interface HeatCell {
  r: number;
  c: number;
  lat: number;
  lon: number;
  risk: (number | null)[];
  wind: (number | null)[];
  rain: (number | null)[];
  snow: (number | null)[];
}

export interface Heatmap {
  bounds: { west: number; east: number; north: number; south: number };
  cols: number;
  rows: number;
  hours: string[];
  cells: HeatCell[];
}

export interface PlanRequest {
  origin: Place | string;
  destination: Place | string;
  departure: string; // ISO 8601 with offset
  load_lb: number;
  interval_mi: 10 | 25 | 50;
  hos: boolean;
}

export class ApiError extends Error {
  fields?: Record<string, string[]>;
  constructor(message: string, fields?: Record<string, string[]>) {
    super(message);
    this.fields = fields;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(path, init);
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError("Can't reach the server. Check your connection and try again.");
  }
  const body = await resp.json().catch(() => null);
  if (!resp.ok) {
    const fields = body?.fields as Record<string, string[]> | undefined;
    const detail = fields
      ? Object.entries(fields)
          .map(([k, v]) => `${k.replace("_", " ")}: ${[v].flat().join(" ")}`)
          .join(" · ")
      : null;
    throw new ApiError(detail ?? body?.error ?? `Request failed (HTTP ${resp.status}).`, fields);
  }
  return body as T;
}

const json = (body: unknown, signal?: AbortSignal): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
  signal,
});

export const api = {
  geocode: (q: string, signal?: AbortSignal) =>
    request<{ results: Place[] }>(`/api/geocode?q=${encodeURIComponent(q)}`, { signal }).then((r) => r.results),
  plan: (body: PlanRequest, signal?: AbortSignal) => request<Plan>("/api/plan", json(body, signal)),
  heatmap: (plan: Plan, signal?: AbortSignal) =>
    request<Heatmap>(
      "/api/heatmap",
      json({ routes: plan.routes.map((r) => r.corridor), departure: plan.departure, load_lb: plan.load_lb }, signal),
    ),
};
