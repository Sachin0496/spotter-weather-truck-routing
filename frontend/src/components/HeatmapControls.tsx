import { useEffect, useRef } from "react";
import type { HeatCell } from "../api";
import { fmtDateTime } from "../format";
import { LEVELS, METRIC_INFO, RISK_COLORS, THRESHOLDS, riskLabel, type Metric } from "../risk";

interface Props {
  hours: string[] | null; // ISO timestamps, index = slider value; null while loading
  hour: number;
  onHour: (h: number) => void;
  metric: Metric;
  onMetric: (m: Metric) => void;
  visible: boolean;
  onVisible: (v: boolean) => void;
  playing: boolean;
  onPlaying: (p: boolean) => void;
  loading: boolean;
  error: string | null;
  truckMile: number | null;
  hover: HeatCell | null;
}

/** Floating panel over the map: 0–48 h forecast slider, metric picker, legend. */
export function HeatmapControls(p: Props) {
  const max = p.hours ? p.hours.length - 1 : 48;
  const { playing, onHour, hour, onPlaying } = p;
  const hourRef = useRef(hour);
  hourRef.current = hour;

  // Play steps an hour at a time; stops at the end.
  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      const next = hourRef.current + 1;
      if (next > max) {
        onPlaying(false);
        return;
      }
      onHour(next);
    }, 450);
    return () => clearInterval(timer);
  }, [playing, max, onHour, onPlaying]);

  const legendTicks = p.metric === "risk" ? LEVELS.map((l) => l) : THRESHOLDS[p.metric].map((t, i) => (i === 0 ? "0" : String(t)));

  return (
    <div className="heat-panel" aria-label="Weather forecast heatmap">
      <div className="heat-row">
        <label className="check">
          <input type="checkbox" checked={p.visible} onChange={(e) => p.onVisible(e.target.checked)} />
          Corridor forecast
        </label>
        <div className="segmented small" role="radiogroup" aria-label="Heatmap layer">
          {(Object.keys(METRIC_INFO) as Metric[]).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={p.metric === m}
              className={p.metric === m ? "on" : ""}
              onClick={() => p.onMetric(m)}
            >
              {m === "risk" ? "Risk" : METRIC_INFO[m].label}
            </button>
          ))}
        </div>
      </div>

      <div className="heat-row slider-row">
        <button
          type="button"
          className="play"
          onClick={() => {
            if (!p.playing && p.hour >= max) p.onHour(0);
            p.onPlaying(!p.playing);
          }}
          disabled={!p.hours}
          aria-label={p.playing ? "Pause" : "Play forecast"}
        >
          {p.playing ? "❚❚" : "▶"}
        </button>
        <input
          type="range"
          min={0}
          max={max}
          step={1}
          value={p.hour}
          disabled={!p.hours}
          onChange={(e) => {
            p.onPlaying(false);
            p.onHour(Number(e.target.value));
          }}
          aria-label="Hours after departure"
          aria-valuetext={`Departure plus ${p.hour} hours`}
        />
        <span className="hour-label">+{p.hour} h</span>
      </div>

      <div className="heat-row meta">
        {p.loading ? (
          <span className="muted">
            <span className="spinner small" aria-hidden /> Loading corridor forecast…
          </span>
        ) : p.error ? (
          <span className="error-text">{p.error}</span>
        ) : p.hours ? (
          <span>
            <b>{fmtDateTime(p.hours[p.hour])}</b>
            {p.truckMile != null ? (
              <span className="muted"> · truck near mile {p.truckMile.toFixed(0)}</span>
            ) : (
              <span className="muted"> · truck not on the road</span>
            )}
          </span>
        ) : (
          <span className="muted">Plan a trip to see the forecast along it.</span>
        )}
      </div>

      <div className="legend">
        <div className="ramp" style={{ background: `linear-gradient(90deg, ${RISK_COLORS.join(",")})` }} />
        <div className="ticks">
          {legendTicks.map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
        {p.metric !== "risk" && <div className="muted unit">{METRIC_INFO[p.metric].unit}, coloured by the risk thresholds</div>}
      </div>

      {p.hover && p.visible && (
        <div className="hover-readout">
          <b>{riskLabel(p.hover.risk[p.hour])}</b> · wind {fmt(p.hover.wind[p.hour], 0)} mph · rain {fmt(p.hover.rain[p.hour], 2)} · snow{" "}
          {fmt(p.hover.snow[p.hour], 2)} in/h
        </div>
      )}
    </div>
  );
}

const fmt = (v: number | null, digits: number) => (v == null ? "—" : v.toFixed(digits));
