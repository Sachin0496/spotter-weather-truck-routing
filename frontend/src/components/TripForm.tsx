import type { Place } from "../api";
import { toLocalInput } from "../format";
import { PlaceInput } from "./PlaceInput";

export interface FormState {
  originText: string;
  origin: Place | null;
  destinationText: string;
  destination: Place | null;
  departure: string; // datetime-local value (viewer's local time)
  loadLb: string;
  interval: 10 | 25 | 50;
  hos: boolean;
}

interface Props {
  form: FormState;
  onChange: (patch: Partial<FormState>) => void;
  onSubmit: () => void;
  loading: boolean;
}

const LOAD_PRESETS = [25_000, 35_000, 45_000];

export function TripForm({ form, onChange, onSubmit, loading }: Props) {
  const now = new Date();
  const max = new Date(now.getTime() + 7 * 24 * 3600_000);
  return (
    <form
      className="trip-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <PlaceInput
        label="Origin"
        placeholder="City, address, or lat, lon"
        text={form.originText}
        value={form.origin}
        onText={(originText) => onChange({ originText, origin: null })}
        onPick={(origin) => onChange({ origin, originText: origin.label })}
      />
      <PlaceInput
        label="Destination"
        placeholder="City, address, or lat, lon"
        text={form.destinationText}
        value={form.destination}
        onText={(destinationText) => onChange({ destinationText, destination: null })}
        onPick={(destination) => onChange({ destination, destinationText: destination.label })}
      />
      <div className="row">
        <div className="field">
          <label htmlFor="departure">Departure</label>
          <input
            id="departure"
            type="datetime-local"
            value={form.departure}
            min={toLocalInput(new Date(now.getTime() - 3600_000))}
            max={toLocalInput(max)}
            onChange={(e) => onChange({ departure: e.target.value })}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="load">Load weight (lb)</label>
          <input
            id="load"
            type="number"
            inputMode="numeric"
            min={0}
            max={200000}
            step={500}
            value={form.loadLb}
            onChange={(e) => onChange({ loadLb: e.target.value })}
            required
          />
        </div>
      </div>
      <div className="chips" aria-label="Load presets">
        {LOAD_PRESETS.map((lb) => (
          <button
            type="button"
            key={lb}
            className={Number(form.loadLb) === lb ? "chip on" : "chip"}
            onClick={() => onChange({ loadLb: String(lb) })}
          >
            {lb / 1000}k lb
          </button>
        ))}
        <span className="hint">Load rules kick in above 30k and 40k lb</span>
      </div>
      <div className="row center">
        <div className="field">
          <span className="label">Weather every</span>
          <div className="segmented" role="radiogroup" aria-label="Checkpoint interval">
            {([10, 25, 50] as const).map((mi) => (
              <button
                type="button"
                role="radio"
                aria-checked={form.interval === mi}
                key={mi}
                className={form.interval === mi ? "on" : ""}
                onClick={() => onChange({ interval: mi })}
              >
                {mi} mi
              </button>
            ))}
          </div>
        </div>
        <label className="check" title="FMCSA hours of service: 30-min break after 8 h driving, 10-h rest after 11 h">
          <input type="checkbox" checked={form.hos} onChange={(e) => onChange({ hos: e.target.checked })} />
          Include HOS rest stops
        </label>
      </div>
      <button className="primary" type="submit" disabled={loading}>
        {loading ? (
          <>
            <span className="spinner" aria-hidden /> Finding routes and checking forecasts…
          </>
        ) : (
          "Find the safest route"
        )}
      </button>
    </form>
  );
}
