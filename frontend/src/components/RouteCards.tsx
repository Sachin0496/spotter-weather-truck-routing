import type { Plan, RouteOption } from "../api";
import { fmtDateTime, fmtDuration, fmtMiles } from "../format";
import { LEVEL_KEYS, LEVELS, RISK_COLORS, UNKNOWN_COLOR, riskColor, riskLabel } from "../risk";

interface Props {
  plan: Plan;
  selectedId: string;
  onSelect: (id: string) => void;
}

export function Recommendation({ plan }: { plan: Plan }) {
  const best = plan.routes.find((r) => r.id === plan.recommended)!;
  const blocked = best.summary.miles_by_level.no_travel > 0;
  return (
    <section className={blocked ? "recommendation warn" : "recommendation"} aria-live="polite">
      <div className="rec-title">
        <span className="badge">{best.id}</span>
        <div>
          <div className="eyebrow">Recommended route</div>
          <strong>
            {fmtMiles(best.distance_mi)} · {fmtDuration(best.trip_hours)} · arrives {fmtDateTime(best.arrival)}
          </strong>
        </div>
      </div>
      {plan.comparisons.length > 0 && (
        <ul className="why">
          {plan.comparisons.map((c) => (
            <li key={c.route}>{capitalize(c.text)}</li>
          ))}
        </ul>
      )}
      {blocked && (
        <p className="alert">
          Even the best route has {fmtMiles(best.summary.miles_by_level.no_travel)} rated <b>No Travel</b>. Consider a
          later departure; use the forecast slider to see when conditions clear.
        </p>
      )}
      {plan.notes.map((n) => (
        <p className="note" key={n}>
          {n}
        </p>
      ))}
    </section>
  );
}

const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function RouteCards({ plan, selectedId, onSelect }: Props) {
  const order = plan.ranking;
  return (
    <div className="cards" role="listbox" aria-label="Route options">
      {plan.routes.map((r) => (
        <RouteCard
          key={r.id}
          route={r}
          rank={order.indexOf(r.id) + 1}
          selected={r.id === selectedId}
          onSelect={() => onSelect(r.id)}
        />
      ))}
    </div>
  );
}

function RouteCard({ route, rank, selected, onSelect }: { route: RouteOption; rank: number; selected: boolean; onSelect: () => void }) {
  const s = route.summary;
  const m = s.miles_by_level;
  const total = route.distance_mi || 1;
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      className={`card${selected ? " selected" : ""}${route.recommended ? " best" : ""}`}
      onClick={onSelect}
    >
      <div className="card-head">
        <span className="badge">{route.id}</span>
        <span className="card-title">
          {fmtMiles(route.distance_mi)} · {fmtDuration(route.trip_hours)}
        </span>
        {route.recommended ? <span className="tag">Best</span> : <span className="rank">#{rank}</span>}
      </div>
      <div className="riskbar" aria-label="Miles by risk level">
        {LEVEL_KEYS.map((k, i) =>
          m[k] > 0 ? (
            <span key={k} style={{ width: `${(m[k] / total) * 100}%`, background: RISK_COLORS[i] }} title={`${LEVELS[i]}: ${fmtMiles(m[k])}`} />
          ) : null,
        )}
        {s.unknown_miles > 0 && (
          <span style={{ width: `${(s.unknown_miles / total) * 100}%`, background: UNKNOWN_COLOR }} title={`No forecast: ${fmtMiles(s.unknown_miles)}`} />
        )}
      </div>
      <dl className="stats">
        <div>
          <dt>Severe+</dt>
          <dd className={m.severe + m.no_travel > 0 ? "bad" : ""}>{fmtMiles(m.severe + m.no_travel)}</dd>
        </div>
        <div>
          <dt>High</dt>
          <dd>{fmtMiles(m.high)}</dd>
        </div>
        <div>
          <dt>Avg risk</dt>
          <dd>{s.avg_risk == null ? "—" : s.avg_risk.toFixed(2)}</dd>
        </div>
        <div>
          <dt>Worst</dt>
          <dd>
            <span className="dot" style={{ background: riskColor(s.max_risk) }} />
            {riskLabel(s.max_risk)}
          </dd>
        </div>
      </dl>
      <div className="card-foot">
        Drive {fmtDuration(route.drive_hours)}
        {route.stops.length > 0 && ` + ${route.stops.length} HOS stop${route.stops.length > 1 ? "s" : ""}`} · arrives{" "}
        {fmtDateTime(route.arrival)}
        {route.via && <div className="muted ellipsis">via {route.via}</div>}
      </div>
    </button>
  );
}
