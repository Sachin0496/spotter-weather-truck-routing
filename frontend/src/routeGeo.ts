// Client-side geometry: risk-coloured route segments and the truck's position
// at a given time (for the forecast slider).

import type { Checkpoint, LngLat, RouteOption } from "./api";

const R_MI = 3958.7613;
const rad = (d: number) => (d * Math.PI) / 180;

export function haversineMi([lon1, lat1]: LngLat, [lon2, lat2]: LngLat): number {
  const dp = rad(lat2 - lat1);
  const dl = rad(lon2 - lon1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(dl / 2) ** 2;
  return 2 * R_MI * Math.asin(Math.min(1, Math.sqrt(a)));
}

export interface MeasuredLine {
  coords: LngLat[];
  cum: number[]; // miles at each vertex, scaled to the route's reported distance
}

/** Cumulative miles along the (display-simplified) geometry, rescaled so mile
 * markers match the server's full-resolution distances. */
export function measure(route: RouteOption): MeasuredLine {
  const coords = route.geometry;
  const cum = [0];
  for (let i = 1; i < coords.length; i++) cum.push(cum[i - 1] + haversineMi(coords[i - 1], coords[i]));
  const k = cum[cum.length - 1] > 0 ? route.distance_mi / cum[cum.length - 1] : 1;
  return { coords, cum: cum.map((d) => d * k) };
}

function lowerBound(arr: number[], x: number): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function pointAt(line: MeasuredLine, mile: number): LngLat {
  const { coords, cum } = line;
  if (mile <= 0) return coords[0];
  if (mile >= cum[cum.length - 1]) return coords[coords.length - 1];
  const i = Math.max(1, lowerBound(cum, mile));
  const span = cum[i] - cum[i - 1] || 1;
  const t = (mile - cum[i - 1]) / span;
  const [x1, y1] = coords[i - 1];
  const [x2, y2] = coords[i];
  return [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t];
}

/** Sub-line between two mile markers. */
export function slice(line: MeasuredLine, from: number, to: number): LngLat[] {
  const { coords, cum } = line;
  const out: LngLat[] = [pointAt(line, from)];
  for (let i = lowerBound(cum, from); i < coords.length && cum[i] < to; i++) {
    if (cum[i] > from) out.push(coords[i]);
  }
  out.push(pointAt(line, to));
  return out;
}

/** Stretch of road each checkpoint stands for: half-way to each neighbour. */
export function checkpointSpans(cps: Checkpoint[], total: number): [number, number][] {
  return cps.map((cp, i) => [
    i === 0 ? 0 : (cps[i - 1].mile + cp.mile) / 2,
    i === cps.length - 1 ? total : (cp.mile + cps[i + 1].mile) / 2,
  ]);
}

/** Mile marker the truck has reached at time `t` (ms), or null outside the trip.
 * Uses checkpoint ETAs plus the HOS stops, so the truck stands still while parked. */
export function mileAtTime(route: RouteOption, t: number): number | null {
  const pts: [number, number][] = route.checkpoints.map((c) => [Date.parse(c.eta), c.mile]);
  for (const s of route.stops) {
    const start = Date.parse(s.start);
    pts.push([start, s.mile], [start + s.hours * 3600_000, s.mile]);
  }
  pts.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (t < pts[0][0] || t > pts[pts.length - 1][0]) return null;
  for (let i = 1; i < pts.length; i++) {
    const [t1, m1] = pts[i];
    if (t <= t1) {
      const [t0, m0] = pts[i - 1];
      return t1 === t0 ? m1 : m0 + ((t - t0) / (t1 - t0)) * (m1 - m0);
    }
  }
  return pts[pts.length - 1][1];
}
