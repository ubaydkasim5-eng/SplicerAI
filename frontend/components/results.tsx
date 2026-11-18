"use client";

import { useMemo, useState } from "react";
import { ArrowRight } from "lucide-react";
import { DirectCard, ItineraryCard } from "@/components/itinerary-card";
import { RouteArc } from "@/components/route-arc";
import { carriersOf } from "@/components/airline-logo";
import { ResultsToolbar, useSortFilter, type Facets } from "@/components/results-toolbar";
import { cn, localTime, money } from "@/lib/utils";
import type { Airport, Carrier, DirectionResult, Itinerary } from "@/lib/types";

const PAGE = 5;

function itineraryFacets(it: Itinerary): Facets {
  const airlines: Carrier[] = [];
  for (const leg of it.legs) {
    for (const c of carriersOf(leg)) if (!airlines.some((a) => a.code === c.code)) airlines.push(c);
  }
  return {
    price: it.spliced_price,
    currency: it.currency,
    minutes: it.total_duration_minutes,
    safety: it.risk.score,
    departs: it.legs[0].departs_local,
    arrives: it.legs[it.legs.length - 1].arrives_local,
    airlines,
    stop: { code: it.waypoint.iata, label: it.waypoint.city },
    simulated: it.legs.some((l) => l.source === "mock"),
  };
}

export function DirectionResults({
  title,
  result,
  passengers,
  sandbox,
  searchId,
  roundTrip = false,
}: {
  title: string;
  result: DirectionResult;
  passengers: number;
  sandbox: boolean;
  searchId?: string | null;
  /** Part of a return search: savings are whole-trip figures. */
  roundTrip?: boolean;
}) {
  const { origin, destination, baseline, waypoints_considered: waypoints } = result;
  const priced = waypoints.filter((w) => w.priced).length;
  const options = result.stop_options ?? [];
  // null = every stop length, cheapest first (default)
  const [nights, setNights] = useState<number | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const all = useMemo(
    () => (nights === null ? result.itineraries : result.itineraries.filter((i) => i.stop_nights === nights)),
    [result.itineraries, nights],
  );
  const sf = useSortFilter(all, itineraryFacets);
  const shown = sf.shown.slice(0, limit);
  const best = result.itineraries[0];

  // Distinct split points, best first, for the route sketch.
  const stops: Airport[] = [];
  for (const i of result.itineraries) {
    if (!stops.some((s) => s.iata === i.waypoint.iata)) stops.push(i.waypoint);
  }

  function choose(n: number | null) {
    setNights(n);
    setLimit(PAGE);
  }

  const stats = [
    [`${Math.round(result.distance_km).toLocaleString("en-US")} km`, "distance"],
    [String(waypoints.length), "split points shortlisted"],
    [String(priced), "priced"],
    [result.combinations_evaluated.toLocaleString("en-US"), "pairings checked"],
  ];

  return (
    <section className="space-y-4">
      <div className="hero-bg rise overflow-hidden rounded-[1.75rem] text-white shadow-float">
        <div className="grid gap-2 p-6 sm:p-8 lg:grid-cols-[1fr_1.1fr] lg:items-center">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-lime">
              {title} · {localTime(`${result.date}T`).date}
            </div>
            <h2 className="mt-2 flex flex-wrap items-center gap-x-3 font-display text-3xl font-bold tracking-tight sm:text-4xl">
              {origin.city} <ArrowRight className="h-6 w-6 text-white/50" aria-hidden /> {destination.city}
            </h2>
            {best ? (
              <p className="mt-4 text-white/70">
                Best split saves{" "}
                <span className="font-display text-2xl font-bold text-lime">{money(best.net_savings, best.currency)}</span>{" "}
                {best.trip ? "on the whole trip " : ""}
                <span className="whitespace-nowrap">
                  ({best.savings_pct}% under the {money(best.direct_price, best.currency)}{" "}
                  {best.trip
                    ? best.trip.baseline_kind === "round_trip"
                      ? "round-trip fare"
                      : "pair of one-way fares"
                    : "regular fare"}
                  )
                </span>
              </p>
            ) : (
              <p className="mt-4 text-white/70">
                {!baseline
                  ? "No regular fare found for this date."
                  : roundTrip
                    ? "No split this way makes the whole trip cheaper."
                    : "The single ticket is the best price for this date."}
              </p>
            )}
          </div>
          <div>
            <RouteArc origin={origin} destination={destination} stops={stops} className="w-full" />
            <div className="-mt-1 flex justify-between px-[3%] font-mono text-sm font-semibold">
              <span>{origin.iata}</span>
              <span>{destination.iata}</span>
            </div>
          </div>
        </div>
        <dl className="grid grid-cols-2 border-t border-white/10 sm:grid-cols-4">
          {stats.map(([value, label]) => (
            <div key={label} className="border-white/10 px-6 py-3 sm:border-l sm:first:border-l-0 sm:px-8">
              <dd className="font-mono text-lg font-semibold tabular-nums">{value}</dd>
              <dt className="text-xs text-white/55">{label}</dt>
            </div>
          ))}
        </dl>
      </div>

      {baseline ? (
        <DirectCard flight={baseline} oneWayOnly={roundTrip} />
      ) : (
        <p className="rounded-3xl border bg-card p-5 text-sm text-muted-foreground">
          No single-ticket fare was found for this route and date, so there is no baseline to compare against.
        </p>
      )}

      {baseline && options.length > 0 && (
        <div className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1 pt-2" role="tablist" aria-label="Filter by stop length">
          {[
            { key: null as number | null, label: "All stops", count: result.itineraries.length, save: best?.net_savings, cur: best?.currency },
            ...options.map((o) => ({ key: o.nights as number | null, label: o.label, count: o.count, save: o.best_savings, cur: o.currency })),
          ].map((t) => {
            const on = nights === t.key;
            return (
              <button
                key={String(t.key)}
                role="tab"
                aria-selected={on}
                onClick={() => choose(t.key)}
                className={cn(
                  "shrink-0 rounded-2xl border px-4 py-2.5 text-left transition-all",
                  on ? "border-ink bg-ink text-white shadow-lift" : "bg-card hover:-translate-y-0.5 hover:shadow-lift",
                )}
              >
                <span className="flex items-center gap-2 text-sm font-semibold">
                  {t.label}
                  <span className={cn("rounded-full px-1.5 font-mono text-[11px]", on ? "bg-white/15" : "bg-muted")}>
                    {t.count}
                  </span>
                </span>
                {t.save !== undefined && t.cur && (
                  <span className={cn("block text-xs", on ? "text-lime" : "text-muted-foreground")}>
                    save up to {money(t.save, t.cur)}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      {baseline && result.itineraries.length === 0 && roundTrip && (
        <p className="rounded-3xl border bg-card p-5 text-sm text-muted-foreground">
          No split in this direction makes the whole trip cheaper than buying it the regular way.
        </p>
      )}

      {baseline && result.itineraries.length === 0 && !roundTrip && (
        <p className="rounded-3xl border bg-card p-5 text-sm text-muted-foreground">
          No cheaper self-transfer exists for this date
          {waypoints.length > 0 ? ` through ${waypoints.map((w) => w.airport.iata).join(", ")}` : ""}. The single
          ticket above is the best price.
        </p>
      )}

      {result.hidden_by_visa > 0 && (
        <p className="text-xs text-muted-foreground">
          {result.hidden_by_visa} cheaper option{result.hidden_by_visa > 1 ? "s were" : " was"} hidden because your
          passport needs a visa at the stop.
        </p>
      )}

      <ResultsToolbar
        state={sf}
        times={[
          { field: "departs", title: `Leaves ${origin.city}` },
          { field: "arrives", title: `Arrives in ${destination.city}` },
        ]}
        stopTitle="Split city"
      />

      <div className="space-y-4" key={`${nights}-${sf.sort}`}>
        {shown.map((it, i) => (
          <ItineraryCard
            key={it.id}
            itinerary={it}
            passengers={passengers}
            sandbox={sandbox}
            searchId={searchId}
            best={best?.id === it.id}
            otherLabel={title === "Outbound" ? "Return" : "Outbound"}
            delay={Math.min(i, PAGE) * 60}
          />
        ))}
      </div>

      {sf.shown.length > limit && (
        <button
          type="button"
          onClick={() => setLimit((n) => n + PAGE)}
          className="w-full rounded-2xl border bg-card py-3 text-sm font-semibold transition-colors hover:bg-ink hover:text-lime"
        >
          Show {Math.min(PAGE, sf.shown.length - limit)} more · {sf.shown.length - limit} left
        </button>
      )}
    </section>
  );
}
