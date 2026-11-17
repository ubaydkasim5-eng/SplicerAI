import { SearchBar } from "@/components/search-bar";
import { DirectionResults } from "@/components/results";
import { listAirports, searchFlights } from "@/lib/api";
import type { SearchParams } from "@/lib/types";

type RawParams = Record<string, string | string[] | undefined>;

function first(v: string | string[] | undefined) {
  return Array.isArray(v) ? v[0] : v;
}

function parse(sp: RawParams): SearchParams | null {
  const origin = first(sp.origin)?.toUpperCase();
  const destination = first(sp.destination)?.toUpperCase();
  const departure_date = first(sp.departure_date);
  if (!origin || !destination || !departure_date) return null;
  const pax = Number.parseInt(first(sp.passengers) ?? "1", 10);
  const nat = first(sp.nationality)?.trim().toUpperCase();
  const stop = (first(sp.stop) ?? "any")
    .split(",")
    .map((x) => Number.parseInt(x, 10))
    .filter((n) => Number.isInteger(n) && n >= 0 && n <= 3);
  return {
    origin,
    destination,
    departure_date,
    return_date: first(sp.return_date) || undefined,
    stopover_mode: ["1", "true"].includes(first(sp.stopover_mode) ?? ""),
    passengers: Number.isFinite(pax) ? Math.min(9, Math.max(1, pax)) : 1,
    nationality: nat && /^[A-Z]{2}$/.test(nat) ? nat : undefined,
    stop_nights: stop.length ? stop : undefined,
  };
}

// Rendered on the server for every request: results arrive in the initial HTML.
export const dynamic = "force-dynamic";

export default async function Page({ searchParams }: { searchParams: Promise<RawParams> }) {
  const query = parse(await searchParams);
  const [airports, outcome] = await Promise.all([listAirports(), query ? searchFlights(query) : null]);
  const today = new Date().toISOString().slice(0, 10);

  return (
    <main className="container max-w-5xl space-y-8 py-8 sm:py-12">
      <header className="space-y-2">
        <p className="text-sm font-semibold uppercase tracking-widest text-accent">Splicer.ai</p>
        <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Two tickets can cost less than one.</h1>
        <p className="max-w-2xl text-muted-foreground">
          We search the airports along your route, pair separate flights with enough time to connect, and show
          what you save against the regular fare — with the connection risk scored up front.
        </p>
      </header>

      <SearchBar
        key={JSON.stringify(query)}
        airports={airports}
        initial={query ?? {}}
        minDate={today}
      />

      {outcome && !outcome.ok && (
        <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
          {outcome.error}
        </p>
      )}

      {outcome?.ok && query && (
        <div className="space-y-10">
          {outcome.data.meta.inventory_source === "mock" && (
            <p className="rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
              Showing simulated flights and prices. Connect a Duffel API token to search live inventory.
            </p>
          )}
          <DirectionResults
            title="Outbound"
            result={outcome.data.outbound}
            passengers={query.passengers}
            sandbox={outcome.data.meta.inventory_source === "mock"}
            searchId={outcome.data.meta.search_id}
          />
          {outcome.data.inbound && (
            <DirectionResults
              title="Return"
              result={outcome.data.inbound}
              passengers={query.passengers}
              sandbox={outcome.data.meta.inventory_source === "mock"}
              searchId={outcome.data.meta.search_id}
            />
          )}
        </div>
      )}

      {!outcome && (
        <p className="text-sm text-muted-foreground">
          Try New York (JFK) to Delhi (DEL), or Seattle (SEA) to Miami (MIA).
        </p>
      )}
    </main>
  );
}
