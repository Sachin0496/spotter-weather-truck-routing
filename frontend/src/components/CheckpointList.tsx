import { useMemo, useState } from "react";
import type { Checkpoint, RouteOption } from "../api";
import { fmtTime } from "../format";
import { riskColor, riskLabel } from "../risk";

interface Props {
  route: RouteOption;
  onHover: (cp: Checkpoint | null) => void;
}

/** Every checkpoint of the selected route, with its ETA, forecast and risk. */
export function CheckpointList({ route, onHover }: Props) {
  const [hazardsOnly, setHazardsOnly] = useState(false);
  const rows = useMemo(
    () => (hazardsOnly ? route.checkpoints.filter((c) => (c.risk ?? 0) >= 1) : route.checkpoints),
    [route, hazardsOnly],
  );
  return (
    <section className="checkpoints">
      <div className="section-head">
        <h2>
          Route {route.id} checkpoints <span className="muted">({route.checkpoints.length})</span>
        </h2>
        <label className="check small">
          <input type="checkbox" checked={hazardsOnly} onChange={(e) => setHazardsOnly(e.target.checked)} />
          Moderate or worse only
        </label>
      </div>
      <div className="table-wrap" onMouseLeave={() => onHover(null)}>
        <table>
          <thead>
            <tr>
              <th>Mile</th>
              <th>ETA</th>
              <th title="Sustained wind (gusts)">Wind mph</th>
              <th>Rain in/h</th>
              <th>Snow in/h</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((cp) => (
              <tr key={cp.mile} onMouseEnter={() => onHover(cp)}>
                <td>{cp.mile.toFixed(0)}</td>
                <td>{fmtTime(cp.eta)}</td>
                {cp.weather ? (
                  <>
                    <td className={cp.components?.wind ? "hot" : ""}>
                      {cp.weather.wind_mph.toFixed(0)} <span className="muted">({cp.weather.gust_mph.toFixed(0)})</span>
                    </td>
                    <td className={cp.components?.rain ? "hot" : ""}>{cp.weather.rain_in_hr.toFixed(2)}</td>
                    <td className={cp.components?.snow ? "hot" : ""}>{cp.weather.snow_in_hr.toFixed(2)}</td>
                  </>
                ) : (
                  <td colSpan={3} className="muted">
                    no forecast
                  </td>
                )}
                <td>
                  <span className="pill" style={{ background: riskColor(cp.risk) }} title={cp.load_rule ? "Raised by load rule" : undefined}>
                    {riskLabel(cp.risk)}
                    {cp.load_rule ? " ⚖" : ""}
                  </span>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={6} className="muted empty">
                  Low risk at every checkpoint.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
