// Risk levels, colours and the continuous "severity" scale shared by the
// checkpoints, route segments and the heatmap.

export const LEVELS = ["Low", "Moderate", "High", "Severe", "No Travel"] as const;
export const LEVEL_KEYS = ["low", "moderate", "high", "severe", "no_travel"] as const;

// Green → amber → orange → red → deep purple. Checked for contrast on the light basemap.
export const RISK_COLORS = ["#2f9e62", "#d9a400", "#ef7a1a", "#d7263d", "#6a1b9a"] as const;
export const UNKNOWN_COLOR = "#9aa3ad";

export const riskColor = (risk: number | null | undefined) =>
  risk == null ? UNKNOWN_COLOR : RISK_COLORS[Math.max(0, Math.min(4, risk))];

export const riskLabel = (risk: number | null | undefined) => (risk == null ? "No forecast" : LEVELS[risk]);

export type Metric = "risk" | "wind" | "rain" | "snow";

// Thresholds where each level starts (Low, Moderate, High, Severe, No Travel),
// straight from the assessment's table. Used to put raw weather values on the
// same 0–4 scale as the risk levels so one colour ramp serves every metric.
export const THRESHOLDS: Record<Exclude<Metric, "risk">, readonly number[]> = {
  wind: [0, 25, 35, 45, 55],
  rain: [0, 0.1, 0.25, 0.5, 1.0],
  snow: [0, 0.5, 1.0, 2.0, 3.0],
};

export const METRIC_INFO: Record<Metric, { label: string; unit: string }> = {
  risk: { label: "Risk (load-aware)", unit: "" },
  wind: { label: "Wind", unit: "mph" },
  rain: { label: "Rain", unit: "in/hr" },
  snow: { label: "Snow", unit: "in/hr" },
};

/** Map a raw value onto 0–4 (fractional), piecewise linear between thresholds. */
export function severity(metric: Metric, value: number): number {
  if (metric === "risk") return value;
  const t = THRESHOLDS[metric];
  if (value <= 0) return 0;
  for (let i = 1; i < t.length; i++) {
    if (value < t[i]) return i - 1 + (value - t[i - 1]) / (t[i] - t[i - 1]);
  }
  return 4;
}
