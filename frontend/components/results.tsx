import { DirectCard, ItineraryCard } from "@/components/itinerary-card";
import type { DirectionResult } from "@/lib/types";

export function DirectionResults({
  title,
  result,
  passengers,
  sandbox,
}: {
  title: string;
  result: DirectionResult;
  passengers: number;
  sandbox: boolean;
}) {
  const { origin, destination, baseline, itineraries, waypoints_considered: waypoints } = result;
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl font-semibold">
          {title}: {origin.city} → {destination.city}
        </h2>
        <p className="text-xs text-muted-foreground">
          {Math.round(result.distance_km).toLocaleString("en-US")} km · {waypoints.length} waypoints ·{" "}
          {result.combinations_evaluated.toLocaleString("en-US")} combinations checked
        </p>
      </div>

      {baseline ? (
        <DirectCard flight={baseline} />
      ) : (
        <p className="rounded-lg border bg-card p-5 text-sm text-muted-foreground">
          No single-ticket fare was found for this route and date, so there is no baseline to compare against.
        </p>
      )}

      {baseline && itineraries.length === 0 && (
        <p className="rounded-lg border bg-card p-5 text-sm text-muted-foreground">
          No cheaper self-transfer exists for this date
          {waypoints.length > 0 ? ` through ${waypoints.map((w) => w.airport.iata).join(", ")}` : ""}. The single
          ticket above is the best price.
        </p>
      )}

      {itineraries.map((it) => (
        <ItineraryCard key={it.id} itinerary={it} passengers={passengers} sandbox={sandbox} />
      ))}
    </section>
  );
}
