// Turns the corridor forecast grid into images for a MapLibre image source.
//
// The backend lays the grid out evenly in longitude and in Web Mercator y, the
// same projection the map uses, so one image stretched over the grid's bounds
// lines up exactly. Each grid cell is upsampled with bilinear interpolation of
// the *values* (not the colours) so the gradients read as weather rather than
// pixels, and cells outside the corridor fade out to transparent.
//
// Images are cached per (metric, hour); after the first view of an hour the
// slider only swaps a cached data URL, which keeps scrubbing smooth.

import type { Heatmap } from "./api";
import { RISK_COLORS, severity, type Metric } from "./risk";

const UPSAMPLE = 6;

function hexToRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

// 0..4 severity → RGBA lookup (256 steps), interpolating between level colours.
const RAMP: Uint8ClampedArray = (() => {
  const stops = RISK_COLORS.map(hexToRgb);
  const out = new Uint8ClampedArray(256 * 4);
  for (let i = 0; i < 256; i++) {
    const s = (i / 255) * 4;
    const k = Math.min(3, Math.floor(s));
    const t = s - k;
    const a = stops[k];
    const b = stops[k + 1];
    out[i * 4] = a[0] + (b[0] - a[0]) * t;
    out[i * 4 + 1] = a[1] + (b[1] - a[1]) * t;
    out[i * 4 + 2] = a[2] + (b[2] - a[2]) * t;
    // Calm air stays faint so the corridor reads as context; hazards pop.
    out[i * 4 + 3] = 255 * Math.min(0.85, 0.1 + 0.45 * s);
  }
  return out;
})();

export class HeatmapRenderer {
  private cache = new Map<string, string>();
  private canvas = document.createElement("canvas");
  private grids = new Map<string, Float32Array>(); // metric:hour → severity grid (NaN = no data)

  constructor(private data: Heatmap) {
    this.canvas.width = data.cols * UPSAMPLE;
    this.canvas.height = data.rows * UPSAMPLE;
  }

  get coordinates(): [[number, number], [number, number], [number, number], [number, number]] {
    const { west, east, north, south } = this.data.bounds;
    return [
      [west, north],
      [east, north],
      [east, south],
      [west, south],
    ];
  }

  /** Severity grid (0–4, NaN where no data) for one metric and hour. */
  grid(metric: Metric, hour: number): Float32Array {
    const key = `${metric}:${hour}`;
    let g = this.grids.get(key);
    if (!g) {
      const { cols, rows, cells } = this.data;
      g = new Float32Array(cols * rows).fill(NaN);
      for (const cell of cells) {
        const v = cell[metric][hour];
        if (v != null) g[cell.r * cols + cell.c] = severity(metric, v);
      }
      this.grids.set(key, g);
    }
    return g;
  }

  /** PNG data URL for the image source. */
  image(metric: Metric, hour: number): string {
    const key = `${metric}:${hour}`;
    const hit = this.cache.get(key);
    if (hit) return hit;

    const { cols, rows } = this.data;
    const g = this.grid(metric, hour);
    const W = cols * UPSAMPLE;
    const H = rows * UPSAMPLE;
    const ctx = this.canvas.getContext("2d")!;
    const img = ctx.createImageData(W, H);
    const px = img.data;
    for (let y = 0; y < H; y++) {
      const gy = (y + 0.5) / UPSAMPLE - 0.5;
      const y0 = Math.floor(gy);
      const ty = gy - y0;
      for (let x = 0; x < W; x++) {
        const gx = (x + 0.5) / UPSAMPLE - 0.5;
        const x0 = Math.floor(gx);
        const tx = gx - x0;
        let sum = 0;
        let wsum = 0;
        for (let dy = 0; dy <= 1; dy++) {
          const yy = y0 + dy;
          if (yy < 0 || yy >= rows) continue;
          const wy = dy ? ty : 1 - ty;
          for (let dx = 0; dx <= 1; dx++) {
            const xx = x0 + dx;
            if (xx < 0 || xx >= cols) continue;
            const v = g[yy * cols + xx];
            if (Number.isNaN(v)) continue;
            const w = wy * (dx ? tx : 1 - tx);
            sum += v * w;
            wsum += w;
          }
        }
        const o = (y * W + x) * 4;
        if (wsum < 0.05) {
          px[o + 3] = 0;
          continue;
        }
        const s = sum / wsum;
        const i = Math.round((Math.min(4, Math.max(0, s)) / 4) * 255) * 4;
        px[o] = RAMP[i];
        px[o + 1] = RAMP[i + 1];
        px[o + 2] = RAMP[i + 2];
        // Soft edge where the corridor ends.
        px[o + 3] = RAMP[i + 3] * Math.min(1, wsum * 1.6);
      }
    }
    ctx.putImageData(img, 0, 0);
    const url = this.canvas.toDataURL("image/png");
    this.cache.set(key, url);
    return url;
  }

  /** Render the remaining hours of a metric in idle time so scrubbing never waits. */
  warm(metric: Metric, startHour: number): () => void {
    let cancelled = false;
    const order = Array.from({ length: this.data.hours.length }, (_, i) => i).sort(
      (a, b) => Math.abs(a - startHour) - Math.abs(b - startHour),
    );
    const idle: (cb: () => void) => void =
      "requestIdleCallback" in window ? (cb) => window.requestIdleCallback(cb) : (cb) => setTimeout(cb, 16);
    const step = () => {
      if (cancelled) return;
      const next = order.find((h) => !this.cache.has(`${metric}:${h}`));
      if (next === undefined) return;
      this.image(metric, next);
      idle(step);
    };
    idle(step);
    return () => {
      cancelled = true;
    };
  }

  /** The forecast cell under a map position, for the hover readout. */
  cellAt(lon: number, lat: number) {
    const { west, east, north, south } = this.data.bounds;
    const { cols, rows, cells } = this.data;
    const col = Math.floor(((lon - west) / (east - west)) * cols);
    const my = (l: number) => Math.log(Math.tan(Math.PI / 4 + (l * Math.PI) / 360));
    const row = Math.floor(((my(north) - my(lat)) / (my(north) - my(south))) * rows);
    if (col < 0 || col >= cols || row < 0 || row >= rows) return null;
    return cells.find((c) => c.r === row && c.c === col) ?? null;
  }
}
