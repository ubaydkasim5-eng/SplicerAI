"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeftRight, ArrowRight, Loader2, Minus, Plus } from "lucide-react";
import { AirportField } from "@/components/airport-field";
import { Button } from "@/components/ui/button";
import { COUNTRIES } from "@/lib/countries";
import { cn } from "@/lib/utils";
import type { Airport, SearchParams } from "@/lib/types";

const FLEX_CHOICES = [
  { value: 0, label: "Exact" },
  { value: 1, label: "±1 day" },
  { value: 2, label: "±2 days" },
];

const STOP_CHOICES = [
  { value: "any", label: "Any" },
  { value: "0", label: "Same day" },
  { value: "1", label: "Next day" },
];

export function SearchBar({
  initial,
  initialAirports,
  minDate,
}: {
  initial: Partial<SearchParams>;
  /** The origin and destination of the current search, resolved on the server. */
  initialAirports: { origin: Airport | null; destination: Airport | null };
  minDate: string;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [origin, setOrigin] = useState<Airport | null>(initialAirports.origin);
  const [destination, setDestination] = useState<Airport | null>(initialAirports.destination);
  const [departure, setDeparture] = useState(initial.departure_date ?? "");
  const [returning, setReturning] = useState(initial.return_date ?? "");
  const [passengers, setPassengers] = useState(initial.passengers ?? 1);
  const [stop, setStop] = useState(initial.stop_nights?.length === 1 ? String(initial.stop_nights[0]) : "any");
  const [nationality, setNationality] = useState(initial.nationality ?? "");
  const [bag, setBag] = useState(!!initial.checked_bag);
  const [flex, setFlex] = useState(initial.flex_days ?? 0);
  const [nearby, setNearby] = useState(initial.nearby ?? true);
  const [error, setError] = useState<string | null>(null);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const o = origin?.iata;
    const d = destination?.iata;
    if (!o) return setError("Choose where you're flying from in the list.");
    if (!d) return setError("Choose where you're flying to in the list.");
    if (o === d) return setError("Origin and destination must differ.");
    if (!departure) return setError("Pick a departure date.");
    if (returning && returning < departure) return setError("Return date is before departure.");
    setError(null);

    const qs = new URLSearchParams({
      origin: o,
      destination: d,
      departure_date: departure,
      passengers: String(passengers),
    });
    if (returning) qs.set("return_date", returning);
    if (stop !== "any") qs.set("stop", stop);
    if (nationality) qs.set("nationality", nationality);
    if (bag) qs.set("bag", "1");
    if (flex) qs.set("flex", String(flex));
    if (!nearby) qs.set("nearby", "0");
    startTransition(() => router.push(`/?${qs.toString()}`));
  }

  function swap() {
    setOrigin(destination);
    setDestination(origin);
  }

  return (
    <form
      onSubmit={submit}
      aria-busy={pending}
      className="relative rounded-[1.75rem] border bg-card p-3 shadow-float sm:p-4"
    >
      <div className="grid gap-2 lg:grid-cols-[2fr_1.15fr]">
        <div className="relative grid grid-cols-2 gap-2">
          <AirportField label="From" value={origin} onChange={setOrigin} placeholder="New York" />
          <AirportField
            label="To"
            value={destination}
            onChange={setDestination}
            placeholder="Delhi"
            className="pl-6"
          />
          <button
            type="button"
            onClick={swap}
            aria-label="Swap origin and destination"
            className="absolute left-1/2 top-1/2 z-10 grid h-9 w-9 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full border bg-card shadow-sm transition-transform hover:rotate-180 hover:bg-ink hover:text-brand"
          >
            <ArrowLeftRight className="h-4 w-4" aria-hidden />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="field">
            <label htmlFor="departure" className="field-label">
              Depart
            </label>
            <input
              id="departure"
              type="date"
              min={minDate}
              value={departure}
              onChange={(e) => setDeparture(e.target.value)}
              required
              className="field-input mt-1 h-8"
            />
            <p className="text-xs text-muted-foreground">Required</p>
          </div>
          <div className="field">
            <label htmlFor="return" className="field-label">
              Return
            </label>
            <input
              id="return"
              type="date"
              min={departure || minDate}
              value={returning}
              onChange={(e) => setReturning(e.target.value)}
              className={cn("field-input mt-1 h-8", !returning && "text-muted-foreground")}
            />
            <p className="text-xs text-muted-foreground">Optional · one way if empty</p>
          </div>
        </div>
      </div>

      <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-[auto_auto_auto_1fr_auto] lg:items-stretch">
        <div className="grid grid-cols-[auto_1fr] gap-2 sm:col-span-2 sm:grid-cols-[auto_auto_1fr] lg:col-span-1">
          <div className="field">
            <span className="field-label" id="pax-label">
              Travellers
            </span>
            <div className="mt-1 flex items-center gap-2" role="group" aria-labelledby="pax-label">
              <button
                type="button"
                onClick={() => setPassengers((n) => Math.max(1, n - 1))}
                disabled={passengers <= 1}
                aria-label="Fewer travellers"
                className="grid h-8 w-8 place-items-center rounded-full border bg-card transition-colors hover:bg-muted disabled:opacity-40"
              >
                <Minus className="h-3.5 w-3.5" aria-hidden />
              </button>
              <span className="w-5 text-center font-mono text-lg font-semibold tabular-nums" aria-live="polite">
                {passengers}
              </span>
              <button
                type="button"
                onClick={() => setPassengers((n) => Math.min(9, n + 1))}
                disabled={passengers >= 9}
                aria-label="More travellers"
                className="grid h-8 w-8 place-items-center rounded-full border bg-card transition-colors hover:bg-muted disabled:opacity-40"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden />
              </button>
            </div>
          </div>
          <div className="field min-w-0">
            <label htmlFor="nationality" className="field-label">
              Passport
            </label>
            <select
              id="nationality"
              value={nationality}
              onChange={(e) => setNationality(e.target.value)}
              className={cn("field-input mt-1 h-8 cursor-pointer truncate", !nationality && "text-muted-foreground")}
            >
              <option value="">Optional · checks visas</option>
              {COUNTRIES.map(([code, name]) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          <div className="field col-span-2 sm:col-span-1">
            <span className="field-label" id="bag-label">
              Checked bag
            </span>
            <div className="mt-1 flex gap-1" role="radiogroup" aria-labelledby="bag-label">
              {[
                { on: false, label: "None" },
                { on: true, label: "1 each" },
              ].map((c) => (
                <button
                  key={c.label}
                  type="button"
                  role="radio"
                  aria-checked={bag === c.on}
                  onClick={() => setBag(c.on)}
                  className={cn(
                    "h-8 shrink-0 rounded-full px-3 text-sm font-medium transition-colors",
                    bag === c.on ? "bg-ink text-brand" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <fieldset className="field min-w-0">
          <legend className="sr-only">Flexible dates</legend>
          <span className="field-label" aria-hidden>
            Dates
          </span>
          <div className="mt-1 flex gap-1 overflow-x-auto" role="radiogroup" aria-label="Flexible dates">
            {FLEX_CHOICES.map((c) => (
              <button
                key={c.value}
                type="button"
                role="radio"
                aria-checked={flex === c.value}
                onClick={() => setFlex(c.value)}
                className={cn(
                  "h-8 shrink-0 rounded-full px-3 text-sm font-medium transition-colors",
                  flex === c.value ? "bg-ink text-brand" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {c.label}
              </button>
            ))}
          </div>
        </fieldset>

        <fieldset className="field min-w-0">
          <legend className="sr-only">Airports</legend>
          <span className="field-label" aria-hidden>
            Airports
          </span>
          <div className="mt-1 flex gap-1 overflow-x-auto" role="radiogroup" aria-label="Airports">
            {[
              { on: false, label: "Exact", hint: "Only the airports you chose" },
              { on: true, label: "+ Nearby", hint: "Also try other airports in each city, like Love Field for Dallas or Gatwick for London" },
            ].map((c) => (
              <button
                key={c.label}
                type="button"
                role="radio"
                aria-checked={nearby === c.on}
                title={c.hint}
                onClick={() => setNearby(c.on)}
                className={cn(
                  "h-8 shrink-0 rounded-full px-3 text-sm font-medium transition-colors",
                  nearby === c.on ? "bg-ink text-brand" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {c.label}
              </button>
            ))}
          </div>
        </fieldset>

        <fieldset className="field min-w-0">
          <legend className="sr-only">How long to stop in between</legend>
          <span className="field-label" aria-hidden>
            Stop in between
          </span>
          <div className="mt-1 flex gap-1 overflow-x-auto" role="radiogroup" aria-label="Stop in between">
            {STOP_CHOICES.map((c) => (
              <button
                key={c.value}
                type="button"
                role="radio"
                aria-checked={stop === c.value}
                onClick={() => setStop(c.value)}
                className={cn(
                  "h-8 shrink-0 rounded-full px-3 text-sm font-medium transition-colors",
                  stop === c.value ? "bg-ink text-brand" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {c.label}
              </button>
            ))}
          </div>
        </fieldset>

        <Button type="submit" variant="accent" size="lg" disabled={pending} className="h-auto min-h-14 rounded-2xl sm:col-span-2 lg:col-span-1 lg:px-8">
          {pending ? <Loader2 className="h-5 w-5 animate-spin" /> : null}
          {pending ? "Searching…" : "Find savings"}
          {!pending && <ArrowRight className="h-5 w-5" aria-hidden />}
        </Button>
      </div>

      {error && (
        <p role="alert" className="mt-3 rounded-xl bg-destructive/10 px-3 py-2 text-sm font-medium text-destructive">
          {error}
        </p>
      )}

      {pending && (
        <div className="mt-3 flex items-center gap-3 text-xs text-muted-foreground" role="status">
          <div className="relative h-1 flex-1 overflow-hidden rounded-full bg-muted">
            <div className="sweep absolute inset-y-0 w-1/3 rounded-full bg-ink" />
          </div>
          Pricing split points along your route…
        </div>
      )}
    </form>
  );
}
