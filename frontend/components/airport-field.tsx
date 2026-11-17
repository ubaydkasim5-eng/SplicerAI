"use client";

import { useId, useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import type { Airport } from "@/lib/types";

/** Best matches for free text: exact code first, then city, then airport name. */
export function matchAirports(airports: Airport[], text: string, limit = 6): Airport[] {
  const q = text.trim().toLowerCase();
  if (!q) return [];
  const scored: [number, Airport][] = [];
  for (const a of airports) {
    const code = a.iata.toLowerCase();
    const city = a.city.toLowerCase();
    const name = a.name.toLowerCase();
    let s = -1;
    if (code === q) s = 0;
    else if (city.startsWith(q)) s = 1;
    else if (code.startsWith(q)) s = 2;
    else if (city.includes(q) || name.includes(q)) s = 3;
    if (s >= 0) scored.push([s, a]);
  }
  return scored
    .sort((x, y) => x[0] - y[0] || x[1].city.localeCompare(y[1].city))
    .slice(0, limit)
    .map(([, a]) => a);
}

/** What the traveller typed, resolved to an airport code (or null). */
export function resolveAirport(airports: Airport[], text: string): string | null {
  const t = text.trim();
  if (/^[A-Za-z]{3}$/.test(t)) return t.toUpperCase();
  return matchAirports(airports, t, 1)[0]?.iata ?? null;
}

export function AirportField({
  label,
  value,
  onChange,
  airports,
  placeholder,
  className,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  airports: Airport[];
  placeholder: string;
  className?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const matches = useMemo(() => matchAirports(airports, value), [airports, value]);
  const chosen = useMemo(
    () => airports.find((a) => a.iata === value.trim().toUpperCase()),
    [airports, value],
  );
  const showList = open && matches.length > 0 && !(matches.length === 1 && chosen);

  function pick(a: Airport) {
    onChange(a.iata);
    setOpen(false);
  }

  return (
    <div className={cn("field relative", className)}>
      <label htmlFor={id} className="field-label">
        {label}
      </label>
      <input
        id={id}
        role="combobox"
        aria-expanded={showList}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        placeholder={placeholder}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={(e) => {
          e.target.select();
          setOpen(true);
        }}
        onBlur={() => {
          setOpen(false);
          // Typed a city and tabbed away: settle on the top match.
          if (!chosen && matches[0]) onChange(matches[0].iata);
        }}
        onKeyDown={(e) => {
          if (!showList) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => (i + 1) % matches.length);
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => (i - 1 + matches.length) % matches.length);
          } else if (e.key === "Enter") {
            e.preventDefault();
            pick(matches[active] ?? matches[0]);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        }}
        className={cn(
          "field-input font-display text-2xl font-semibold tracking-tight",
          chosen && "font-mono uppercase tracking-normal",
        )}
      />
      <p className="truncate text-xs text-muted-foreground">
        {chosen ? `${chosen.city} · ${chosen.name}` : "City or airport code"}
      </p>

      {showList && (
        <ul
          id={`${id}-list`}
          role="listbox"
          className="absolute left-0 top-full z-30 mt-2 w-[min(22rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border bg-card p-1.5 shadow-float"
        >
          {matches.map((a, i) => (
            <li key={a.iata} role="option" aria-selected={i === active}>
              <button
                type="button"
                // mousedown fires before the input's blur, so the pick is not lost
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(a);
                }}
                onMouseEnter={() => setActive(i)}
                className={cn(
                  "flex w-full items-center gap-3 rounded-xl px-3 py-2 text-left",
                  i === active && "bg-muted",
                )}
              >
                <span className="w-11 shrink-0 rounded-md bg-ink py-1 text-center font-mono text-xs font-semibold text-lime">
                  {a.iata}
                </span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold">{a.city}</span>
                  <span className="block truncate text-xs text-muted-foreground">{a.name}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
