import { useEffect, useId, useRef, useState } from "react";
import { api, type Place } from "../api";

interface Props {
  label: string;
  value: Place | null;
  text: string;
  onText: (text: string) => void;
  onPick: (place: Place) => void;
  placeholder?: string;
}

/** Text box with debounced place suggestions (keyboard accessible combobox). */
export function PlaceInput({ label, value, text, onText, onPick, placeholder }: Props) {
  const id = useId();
  const [options, setOptions] = useState<Place[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [loading, setLoading] = useState(false);
  const skipNext = useRef(false);

  useEffect(() => {
    if (skipNext.current) {
      skipNext.current = false;
      return;
    }
    const q = text.trim();
    if (q.length < 3 || (value && value.label === text)) {
      setOptions([]);
      return;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      setLoading(true);
      api
        .geocode(q, ctrl.signal)
        .then((results) => {
          setOptions(results);
          setActive(results.length ? 0 : -1);
          setOpen(true);
        })
        .catch(() => setOptions([]))
        .finally(() => setLoading(false));
    }, 250);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [text, value]);

  const pick = (p: Place) => {
    skipNext.current = true;
    onPick(p);
    setOpen(false);
    setOptions([]);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (!open || !options.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => (a + 1) % options.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => (a - 1 + options.length) % options.length);
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      pick(options[active]);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  };

  return (
    <div className="field place">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        role="combobox"
        aria-expanded={open && options.length > 0}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        autoComplete="off"
        value={text}
        placeholder={placeholder}
        onChange={(e) => onText(e.target.value)}
        onKeyDown={onKey}
        onFocus={() => options.length && setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
      />
      {loading && <span className="spinner small" aria-hidden />}
      {open && options.length > 0 && (
        <ul id={`${id}-list`} role="listbox" className="suggestions">
          {options.map((p, i) => (
            <li
              key={`${p.label}-${p.lat}`}
              role="option"
              aria-selected={i === active}
              className={i === active ? "active" : ""}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(p);
              }}
              onMouseEnter={() => setActive(i)}
            >
              {p.label}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
