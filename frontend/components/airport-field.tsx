"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Airport } from "@/lib/types";

// Shared across both fields so retyping "lon" is instant.
const cache = new Map<string, Airport[]>();

async function suggest(text: string, signal: AbortSignal): Promise<Airport[]> {
  const q = text.trim().toLowerCase();
  if (!q) return [];
  const hit = cache.get(q);
  if (hit) return hit;
  const res = await fetch(`/api/airports?q=${encodeURIComponent(q)}&limit=8`, { signal });
  if (!res.ok) return [];
  const list = (await res.json()) as Airport[];
  cache.set(q, list);
  return list;
}

/**
 * Airport picker over the backend's full airport list (5,000+). Type a city,
 * airport name, old name ("Bombay") or code; pick with arrows + Enter, a click,
 * or just tab away to take the top match.
 */
export function AirportField({
  label,
  value,
  onChange,
  placeholder,
  className,
}: {
  label: string;
  value: Airport | null;
  onChange: (a: Airport | null) => void;
  placeholder: string;
  className?: string;
}) {
  const id = useId();
  const [text, setText] = useState(value?.iata ?? "");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [matches, setMatches] = useState<Airport[]>([]);
  const [loading, setLoading] = useState(false);
  const typed = useRef(false);

  // Follow outside changes (swap button, new search) without clobbering typing.
  useEffect(() => {
    if (!typed.current) setText(value?.iata ?? "");
  }, [value]);

  useEffect(() => {
    if (!typed.current || !text.trim()) {
      setMatches([]);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    const t = setTimeout(() => {
      suggest(text, ctrl.signal)
        .then((list) => {
          setMatches(list);
          setActive(0);
          // Typed an exact code: select it straight away.
          const exact = list.find((a) => a.iata === text.trim().toUpperCase());
          if (exact && text.trim().length === 3) onChange(exact);
        })
        .catch(() => {})
        .finally(() => setLoading(false));
    }, 120);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
    // onChange is a state setter from the parent; it never changes identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);

  const showList = open && typed.current && matches.length > 0 && !(value && matches.length === 1);

  function pick(a: Airport) {
    typed.current = false;
    onChange(a);
    setText(a.iata);
    setOpen(false);
  }

  return (
    <div className={cn("field relative", className)}>
      <label htmlFor={id} className="field-label">
        {label}
      </label>
      <div className="flex items-center gap-2">
        <input
          id={id}
          role="combobox"
          aria-expanded={showList}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={text}
          onChange={(e) => {
            typed.current = true;
            setText(e.target.value);
            if (value) onChange(null);
            setOpen(true);
          }}
          onFocus={(e) => {
            e.target.select();
            setOpen(true);
          }}
          onBlur={() => {
            setOpen(false);
            // Typed a city and tabbed away: settle on the top match.
            if (!value && matches[0]) pick(matches[0]);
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
            value && "font-mono uppercase tracking-normal",
          )}
        />
        {loading && <Loader2 className="h-4 w-4 shrink-0 animate-spin text-muted-foreground" aria-hidden />}
      </div>
      <p className="truncate text-xs text-muted-foreground">
        {value ? `${value.city} · ${value.name}` : "City, airport or code"}
      </p>

      {showList && (
        <ul
          id={`${id}-list`}
          role="listbox"
          className="absolute left-0 top-full z-30 mt-2 w-[min(24rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border bg-card p-1.5 shadow-float"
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
                <span className="w-11 shrink-0 rounded-md bg-ink py-1 text-center font-mono text-xs font-semibold text-brand">
                  {a.iata}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold">{a.city}</span>
                  <span className="block truncate text-xs text-muted-foreground">{a.name}</span>
                </span>
                <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{a.country}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
