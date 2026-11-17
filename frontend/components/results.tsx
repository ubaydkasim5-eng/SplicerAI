"use client";

import { useState } from "react";
import { DirectCard, ItineraryCard } from "@/components/itinerary-card";
import { cn, money } from "@/lib/utils";
import type { DirectionResult } from "@/lib/types";

export function DirectionResults({
  title,
  result,
  passengers,
  sandbox,
  searchId,
}: {
  title: string;
  result: DirectionResult;
  passengers: number;
  sandbox: boolean;
  searchId?: string | null;
}) {
  const { origin, destination, baseline, waypoints_considered: waypoints } = result;
  const priced = waypoints.filter((w) => w.priced).length;
  const options = result.stop_options ?? [];
  // null = every stop length, cheapest first (default)
  const [nights, setNights] = useState<number | null>(null);
  const shown = nights === null ? result.itineraries : result.itineraries.filter((i) => i.stop_nights === nights);
  const best = result.itineraries[0];

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl font-semibold">
          {title}: {origin.city} → {destination.city}
        </h2>
        <p className="text-xs text-muted-foreground">
          {Math.round(result.distance_km).toLocaleString("en-US")} km · {waypoints.length} split points shortlisted ·{" "}
          {priced} priced live · {result.combinations_evaluated.toLocaleString("en-US")} combinations checked
        </p>
      </div>

      {baseline ? (
        <DirectCard flight={baseline} />
      ) : (
        <p className="rounded-lg border bg-card p-5 text-sm text-muted-foreground">
          No single-ticket fare was found for this route and date, so there is no baseline to compare against.
        </p>
      )}

      {baseline && options.length > 0 && (
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filter by stop length">
          <button
            role="tab"
            aria-selected={nights === null}
            onClick={() => setNights(null)}
            className={cn(
              "rounded-lg border px-3 py-2 text-left text-sm",
              nights === null ? "border-accent bg-accent/10" : "hover:bg-muted",
            )}
          >
            <span className="block font-medium">All</span>
            {best && (
              <span className="block text-xs text-muted-foreground">
                save up to {money(best.net_savings, best.currency)}
              </span>
            )}
          </button>
          {options.map((o) => (
            <button
              key={o.nights}
              role="tab"
              aria-selected={nights === o.nights}
              onClick={() => setNights(o.nights)}
              className={cn(
                "rounded-lg border px-3 py-2 text-left text-sm",
                nights === o.nights ? "border-accent bg-accent/10" : "hover:bg-muted",
              )}
            >
              <span className="block font-medium">
                {o.label} <span className="text-xs font-normal text-muted-foreground">({o.count})</span>
              </span>
              <span className="block text-xs text-muted-foreground">
                from {money(o.best_spliced_price, o.currency)} · save {money(o.best_savings, o.currency)}
              </span>
            </button>
          ))}
        </div>
      )}

      {baseline && result.itineraries.length === 0 && (
        <p className="rounded-lg border bg-card p-5 text-sm text-muted-foreground">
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

      {shown.map((it) => (
        <ItineraryCard key={it.id} itinerary={it} passengers={passengers} sandbox={sandbox} searchId={searchId} />
      ))}
    </section>
  );
}
