import { describe, expect, it } from "vitest";
import type { RouteOption } from "./api";
import { severity } from "./risk";
import { checkpointSpans, measure, mileAtTime, pointAt, slice } from "./routeGeo";

describe("severity", () => {
  it("maps thresholds onto the 0–4 risk scale", () => {
    expect(severity("wind", 0)).toBe(0);
    expect(severity("wind", 25)).toBe(1);
    expect(severity("wind", 30)).toBeCloseTo(1.5);
    expect(severity("wind", 55)).toBe(4);
    expect(severity("wind", 80)).toBe(4);
    expect(severity("rain", 0.25)).toBe(2);
    expect(severity("snow", 2.5)).toBeCloseTo(3.5);
    expect(severity("risk", 3)).toBe(3);
  });
});

const T0 = Date.parse("2026-01-01T00:00:00Z");
const iso = (h: number) => new Date(T0 + h * 3600_000).toISOString();

function route(): RouteOption {
  // ~69 mi due north, 60 mph, a 10-hour rest at mile 30.
  return {
    id: "A",
    recommended: true,
    source: "osrm",
    via: "",
    distance_mi: 69,
    drive_hours: 1.15,
    trip_hours: 11.15,
    arrival: iso(11.15),
    summary: { miles_by_level: { low: 69, moderate: 0, high: 0, severe: 0, no_travel: 0 }, unknown_miles: 0, avg_risk: 0, max_risk: 0 },
    geometry: [
      [0, 0],
      [0, 0.5],
      [0, 1],
    ],
    corridor: [],
    stops: [{ kind: "rest", lon: 0, lat: 0.43, mile: 30, start: iso(0.5), hours: 10 }],
    checkpoints: [
      { mile: 0, lat: 0, lon: 0, eta: iso(0), segment_miles: 12.5, weather: null, risk: 0 },
      { mile: 25, lat: 0.36, lon: 0, eta: iso(25 / 60), segment_miles: 25, weather: null, risk: 0 },
      { mile: 50, lat: 0.72, lon: 0, eta: iso(10 + 50 / 60), segment_miles: 22, weather: null, risk: 0 },
      { mile: 69, lat: 1, lon: 0, eta: iso(11.15), segment_miles: 9.5, weather: null, risk: 0 },
    ],
  };
}

describe("route geometry", () => {
  it("rescales display geometry to the reported distance", () => {
    const line = measure(route());
    expect(line.cum[line.cum.length - 1]).toBeCloseTo(69);
    expect(pointAt(line, 34.5)[1]).toBeCloseTo(0.5);
  });

  it("slices between mile markers", () => {
    const part = slice(measure(route()), 10, 50);
    expect(part[0][1]).toBeCloseTo(10 / 69);
    expect(part[part.length - 1][1]).toBeCloseTo(50 / 69);
    expect(part).toHaveLength(3); // start, the middle vertex, end
  });

  it("gives each checkpoint the half-way spans", () => {
    expect(checkpointSpans(route().checkpoints, 69)).toEqual([
      [0, 12.5],
      [12.5, 37.5],
      [37.5, 59.5],
      [59.5, 69],
    ]);
  });
});

describe("truck position over time", () => {
  it("stands still during a rest stop and is off the road outside the trip", () => {
    const r = route();
    expect(mileAtTime(r, T0 - 1)).toBeNull();
    expect(mileAtTime(r, T0 + 5 * 3600_000)).toBe(30); // parked
    expect(mileAtTime(r, T0 + 9 * 3600_000)).toBe(30);
    expect(mileAtTime(r, T0 + 12 * 3600_000)).toBeNull(); // arrived
    const early = mileAtTime(r, T0 + 0.25 * 3600_000)!;
    expect(early).toBeGreaterThan(10);
    expect(early).toBeLessThan(20);
  });
});
