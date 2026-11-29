"use client";

import { useMemo, useState } from "react";
import { ArrowDownUp, Moon, SlidersHorizontal, Sun, Sunrise, Sunset, X } from "lucide-react";
import { AirlineLogo } from "@/components/airline-logo";
import { cn, duration, money } from "@/lib/utils";
import type { Carrier } from "@/lib/types";

/** What the toolbar needs to know about one result to sort and filter it. */
export interface Facets {
  price: number;
  currency: string;
  /** Door to door (used for sorting by speed). */
  minutes: number;
  /** Time in the air, and time on the ground between flights, across the whole trip. */
  flying?: number;
  ground?: number;
  /** Risk score, 0-100: higher is safer. */
  safety: number;
  /** Airport-local ISO time the trip starts. */
  departs: string;
  /** Airport-local ISO time the outbound journey ends. */
  arrives: string;
  /** Return trips: airport-local ISO time the journey home starts. */
  heads_home?: string;
  airlines: Carrier[];
  stop: { code: string; label: string };
  /** "Regular ticket", "Same-day split", "Overnight split"... for the Type filter. */
  kind: string;
  simulated: boolean;
  /** Splits: price plus the cost of their risk and hassle (backend value.py). Regular tickets: unset. */
  effective?: number;
  /** A night spent in an airport. */
  airportNight?: boolean;
}

/** One number that balances price, time, risk and hassle, like the "Best" sort on flight sites:
 *  each hour of travel counts as $10 for every option (backend value_hour_usd). A split also carries the expected cost of
 *  a missed connection and of its hassle (airport nights, 2 am landings, re-checking bags), worked
 *  out by the backend, so it only ranks first when it is still the better deal after those. */
const HOUR_USD = 10;

export function bestValue(f: Facets): number {
  if (f.effective != null) return f.effective + HOUR_USD * (f.minutes / 60);
  const riskCost = f.safety < 50 ? 0.15 : f.safety < 75 ? 0.05 : 0;   // round-trip splits: rough version
  return f.price * (1 + riskCost) + HOUR_USD * (f.minutes / 60);
}

export type SortKey = "best" | "cheapest" | "fastest" | "safest" | "depart_early" | "depart_late" | "arrive_early";

const SORTS: { key: SortKey; label: string }[] = [
  { key: "best", label: "Best overall" },
  { key: "cheapest", label: "Cheapest" },
  { key: "fastest", label: "Fastest" },
  { key: "safest", label: "Safest connection" },
  { key: "depart_early", label: "Departure: earliest" },
  { key: "depart_late", label: "Departure: latest" },
  { key: "arrive_early", label: "Arrival: earliest" },
];

const PARTS = [
  { key: "night", label: "Night", hours: "00–05", icon: Moon, from: 0, to: 5 },
  { key: "morning", label: "Morning", hours: "05–12", icon: Sunrise, from: 5, to: 12 },
  { key: "afternoon", label: "Afternoon", hours: "12–18", icon: Sun, from: 12, to: 18 },
  { key: "evening", label: "Evening", hours: "18–24", icon: Sunset, from: 18, to: 24 },
] as const;

function partOf(iso: string): string {
  const h = Number.parseInt(iso.slice(11, 13), 10) || 0;
  return PARTS.find((p) => h >= p.from && h < p.to)?.key ?? "night";
}

type TimeField = "departs" | "arrives" | "heads_home";
type Selection = {
  departs: string[];
  arrives: string[];
  heads_home: string[];
  airlines: string[];
  stops: string[];
  kinds: string[];
  comfort: string[];
};
const NONE: Selection = { departs: [], arrives: [], heads_home: [], airlines: [], stops: [], kinds: [], comfort: [] };

/** Sort and filter state for a list of results. Filters OR within a group and AND across groups. */
export function useSortFilter<T>(items: T[], facets: (t: T) => Facets) {
  const [sort, setSort] = useState<SortKey>("best");
  const [sel, setSel] = useState<Selection>(NONE);
  const rows = useMemo(() => items.map((item) => ({ item, f: facets(item) })), [items, facets]);

  const shown = useMemo(() => {
    const keep = rows.filter(({ f }) => {
      if (sel.departs.length && !sel.departs.includes(partOf(f.departs))) return false;
      if (sel.arrives.length && !sel.arrives.includes(partOf(f.arrives))) return false;
      if (sel.heads_home.length && (!f.heads_home || !sel.heads_home.includes(partOf(f.heads_home)))) return false;
      if (sel.airlines.length && !f.airlines.some((a) => sel.airlines.includes(a.code))) return false;
      if (sel.stops.length && !sel.stops.includes(f.stop.code)) return false;
      if (sel.kinds.length && !sel.kinds.includes(f.kind)) return false;
      if (sel.comfort.includes("no_airport_night") && f.airportNight) return false;
      return true;
    });
    const by: Record<SortKey, (a: Facets, b: Facets) => number> = {
      best: (a, b) => bestValue(a) - bestValue(b),
      cheapest: (a, b) => a.price - b.price || a.minutes - b.minutes,
      fastest: (a, b) => a.minutes - b.minutes || a.price - b.price,
      safest: (a, b) => b.safety - a.safety || a.price - b.price,
      depart_early: (a, b) => a.departs.localeCompare(b.departs) || a.price - b.price,
      depart_late: (a, b) => b.departs.localeCompare(a.departs) || a.price - b.price,
      arrive_early: (a, b) => a.arrives.localeCompare(b.arrives) || a.price - b.price,
    };
    return [...keep].sort((a, b) => by[sort](a.f, b.f)).map((r) => r.item);
  }, [rows, sel, sort]);

  function toggle(group: keyof Selection, value: string) {
    setSel((s) => ({
      ...s,
      [group]: s[group].includes(value) ? s[group].filter((v) => v !== value) : [...s[group], value],
    }));
  }

  const active = Object.values(sel).reduce((n, v) => n + v.length, 0);
  return { rows, shown, sort, setSort, sel, toggle, clear: () => setSel(NONE), active };
}

type State = ReturnType<typeof useSortFilter<unknown>>;

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors",
        on ? "border-ink bg-ink text-white" : "bg-card hover:border-foreground/30",
      )}
    >
      {children}
    </button>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{title}</legend>
      <div className="flex flex-wrap gap-2">{children}</div>
    </fieldset>
  );
}

/**
 * Sort tabs (cheapest / fastest / safest, each with its best value), a sort
 * menu for departure and arrival times, and a filter panel.
 */
export function ResultsToolbar({
  state,
  times,
  stopTitle,
}: {
  state: State;
  /** Which time filters to offer, with their titles. */
  times: { field: TimeField; title: string }[];
  stopTitle: string;
}) {
  const { rows, shown, sort, setSort, sel, toggle, clear, active } = state;
  const [open, setOpen] = useState(false);
  const fs = rows.map((r) => r.f);
  if (fs.length < 2) return null;

  const top = (pick: (a: Facets, b: Facets) => number) => [...fs].sort(pick)[0];
  const best = top((a, b) => bestValue(a) - bestValue(b));
  const cheap = top((a, b) => a.price - b.price || a.minutes - b.minutes);
  const fast = top((a, b) => a.minutes - b.minutes || a.price - b.price);
  const tabs: { key: SortKey; label: string; f: Facets }[] = [
    { key: "best", label: "Best", f: best },
    { key: "cheapest", label: "Cheapest", f: cheap },
    { key: "fastest", label: "Fastest", f: fast },
  ];
  const kinds = new Map<string, number>();
  for (const f of fs) kinds.set(f.kind, (kinds.get(f.kind) ?? 0) + 1);

  const airlines = new Map<string, Carrier & { n: number; simulated: boolean }>();
  const stops = new Map<string, { label: string; n: number }>();
  for (const f of fs) {
    for (const a of f.airlines) {
      const cur = airlines.get(a.code);
      airlines.set(a.code, { ...a, name: cur?.name && cur.name !== a.code ? cur.name : a.name, n: (cur?.n ?? 0) + 1, simulated: f.simulated });
    }
    const s = stops.get(f.stop.code);
    stops.set(f.stop.code, { label: f.stop.label, n: (s?.n ?? 0) + 1 });
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 overflow-hidden rounded-2xl border bg-card shadow-lift">
        {tabs.map((t, i) => {
          const on = sort === t.key;
          return (
            <button
              key={t.key}
              type="button"
              aria-pressed={on}
              onClick={() => setSort(t.key)}
              className={cn(
                "relative px-3 py-3 text-left transition-colors sm:px-5",
                i > 0 && "border-l",
                on ? "bg-ink text-white" : "hover:bg-muted",
              )}
            >
              <span className="block text-xs font-semibold sm:text-sm">{t.label}</span>
              <span className={cn("block font-mono text-base font-bold tabular-nums sm:text-lg", on && "text-brand")}>
                {money(t.f.price, t.f.currency)}
              </span>
              <span className={cn("block text-[11px]", on ? "text-white/60" : "text-muted-foreground")}>
                {t.f.flying != null && t.f.ground != null ? (
                  <>
                    <span className="block">
                      <span className={cn("font-semibold", on ? "text-white" : "text-foreground")}>{duration(t.f.flying)}</span>{" "}
                      flying
                    </span>
                    <span className="block">
                      {t.f.ground > 0 ? `+ ${duration(t.f.ground)} layovers` : "no layovers"} · {t.f.kind.toLowerCase()}
                    </span>
                  </>
                ) : (
                  <>
                    {duration(t.f.minutes)} · {t.f.kind.toLowerCase()}
                  </>
                )}
              </span>
              {on && <span className="absolute inset-x-0 bottom-0 h-0.5 bg-brand" />}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className={cn(
            "inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-sm font-semibold transition-colors",
            open || active ? "border-ink bg-ink text-white" : "bg-card hover:border-foreground/30",
          )}
        >
          <SlidersHorizontal className="h-4 w-4" aria-hidden />
          Filters
          {active > 0 && <span className="rounded-full bg-brand px-1.5 font-mono text-[11px] text-ink">{active}</span>}
        </button>
        <label className="inline-flex items-center gap-2 rounded-xl border bg-card px-3 py-2 text-sm">
          <ArrowDownUp className="h-4 w-4 text-muted-foreground" aria-hidden />
          <span className="sr-only">Sort by</span>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as SortKey)}
            className="cursor-pointer bg-transparent font-semibold outline-none"
          >
            {SORTS.map((s) => (
              <option key={s.key} value={s.key}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
        {active > 0 && (
          <button
            type="button"
            onClick={clear}
            className="inline-flex items-center gap-1 text-xs font-semibold text-muted-foreground hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden /> Clear filters
          </button>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          Showing {shown.length} of {fs.length}
        </span>
      </div>

      {open && (
        <div className="grid gap-5 rounded-2xl border bg-card p-4 shadow-lift sm:grid-cols-2 sm:p-5">
          {times.map(({ field, title }) => {
            const present = new Set(fs.map((f) => f[field]).filter(Boolean).map((t) => partOf(t as string)));
            return (
              <Group key={field} title={title}>
                {PARTS.filter((p) => present.has(p.key)).map((p) => (
                  <Chip key={p.key} on={sel[field].includes(p.key)} onClick={() => toggle(field, p.key)}>
                    <p.icon className="h-3.5 w-3.5" aria-hidden />
                    {p.label}
                    <span className="font-mono text-[10px] opacity-60">{p.hours}</span>
                  </Chip>
                ))}
              </Group>
            );
          })}
          {fs.some((f) => f.airportNight) && (
            <Group title="Comfort">
              <Chip on={sel.comfort.includes("no_airport_night")} onClick={() => toggle("comfort", "no_airport_night")}>
                <Moon className="h-3.5 w-3.5" aria-hidden />
                No nights in airports
                <span className="font-mono text-[10px] opacity-60">{fs.filter((f) => f.airportNight).length} hidden</span>
              </Chip>
            </Group>
          )}
          {kinds.size > 1 && (
            <Group title="Type">
              {[...kinds.entries()].map(([k, n]) => (
                <Chip key={k} on={sel.kinds.includes(k)} onClick={() => toggle("kinds", k)}>
                  {k}
                  <span className="font-mono text-[10px] opacity-60">{n}</span>
                </Chip>
              ))}
            </Group>
          )}
          <Group title="Airlines">
            {[...airlines.values()]
              .sort((a, b) => b.n - a.n || a.name.localeCompare(b.name))
              .map((a) => (
                <Chip key={a.code} on={sel.airlines.includes(a.code)} onClick={() => toggle("airlines", a.code)}>
                  <AirlineLogo carrier={a} simulated={a.simulated} size={18} className="rounded" />
                  {a.name}
                  <span className="font-mono text-[10px] opacity-60">{a.n}</span>
                </Chip>
              ))}
          </Group>
          {[...stops.keys()].filter((c) => c !== "-").length > 1 && (
            <Group title={stopTitle}>
              {[...stops.entries()].filter(([code]) => code !== "-").map(([code, s]) => (
                <Chip key={code} on={sel.stops.includes(code)} onClick={() => toggle("stops", code)}>
                  {s.label}
                  <span className="font-mono text-[10px] opacity-60">{code}</span>
                </Chip>
              ))}
            </Group>
          )}
        </div>
      )}

      {shown.length === 0 && (
        <p className="rounded-2xl border bg-card p-4 text-sm text-muted-foreground">
          Nothing matches these filters.{" "}
          <button type="button" onClick={clear} className="font-semibold text-foreground underline">
            Clear filters
          </button>
        </p>
      )}
    </div>
  );
}
