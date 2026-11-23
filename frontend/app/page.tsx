import { Suspense } from "react";
import Link from "next/link";
import { ArrowRight, Route, ShieldCheck, Split } from "lucide-react";
import { SearchBar } from "@/components/search-bar";
import { DirectionResults } from "@/components/results";
import { TripVerdict } from "@/components/trip-verdict";
import { RiskNotice } from "@/components/risk-consent";
import { PriceHints, PricesChecked } from "@/components/price-accuracy";
import { RoundTripSplits } from "@/components/round-trip-split-card";
import { RouteMap } from "@/components/results";
import { Searching } from "@/components/searching";
import { FareGridView, FareGridLoading } from "@/components/fare-grid";
import { WatchForm } from "@/components/watch-form";
import { fareGrid, getAirport, regularFares, searchFlights, type SearchOutcome } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Airport, FareGrid, QuickFares, SearchParams } from "@/lib/types";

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
    .filter((n) => Number.isInteger(n) && n >= 0 && n <= 1);
  return {
    origin,
    destination,
    departure_date,
    return_date: first(sp.return_date) || undefined,
    stopover_mode: ["1", "true"].includes(first(sp.stopover_mode) ?? ""),
    passengers: Number.isFinite(pax) ? Math.min(9, Math.max(1, pax)) : 1,
    nationality: nat && /^[A-Z]{2}$/.test(nat) ? nat : undefined,
    stop_nights: stop.length ? stop : undefined,
    checked_bag: first(sp.bag) === "1",
    flex_days: Math.min(2, Math.max(0, Number.parseInt(first(sp.flex) ?? "0", 10) || 0)),
    nearby: first(sp.nearby) !== "0",   // on unless the search asked for exact airports
  };
}

const STARTERS = [
  { from: "JFK", fromCity: "New York", to: "DEL", toCity: "Delhi" },
  { from: "LHR", fromCity: "London", to: "SYD", toCity: "Sydney" },
  { from: "GRU", fromCity: "São Paulo", to: "FRA", toCity: "Frankfurt" },
  { from: "SEA", fromCity: "Seattle", to: "MIA", toCity: "Miami" },
];

const STEPS = [
  {
    icon: Route,
    title: "We scan the airports along your way",
    body: "Not a fixed list of mega-hubs: any airport close to your flight path that has flights on both sides.",
  },
  {
    icon: Split,
    title: "We pair two separate tickets",
    body: "Same-day connections with hours to spare, or an overnight stop when the next day's flight is cheaper.",
  },
  {
    icon: ShieldCheck,
    title: "You see the saving and the risk",
    body: "Every option is priced against the regular fare and scored for how safe the connection is, before you pay.",
  },
];

// Rendered on the server for every request: results arrive in the initial HTML.
export const dynamic = "force-dynamic";

export default async function Page({ searchParams }: { searchParams: Promise<RawParams> }) {
  const query = parse(await searchParams);
  // Start both searches now without waiting: the regular fares come back in seconds and show
  // inside the "searching" panel; the full split search streams in when it's done. They share
  // their price requests on the backend, so the quick one costs nothing extra.
  const startedAt = Date.now();
  const quick = query ? regularFares(query) : null;
  const full = query ? searchFlights(query) : null;
  const grid = query?.flex_days ? fareGrid(query) : null;
  const [origin, destination] = await Promise.all([
    query ? getAirport(query.origin) : null,
    query ? getAirport(query.destination) : null,
  ]);
  const now = new Date();
  const today = now.toISOString().slice(0, 10);
  const inFourWeeks = new Date(now.getTime() + 28 * 864e5).toISOString().slice(0, 10);

  return (
    <>
      <div className={cn("theme-dark hero-bg text-white", query ? "pb-28" : "pb-36 sm:pb-40")}>
        <nav className="container flex items-center justify-between py-5">
          <Link href="/" className="flex items-center gap-2 font-display text-xl font-bold tracking-tight">
            <span className="grid h-8 w-8 place-items-center rounded-xl bg-brand text-ink">
              <Split className="h-4 w-4" aria-hidden />
            </span>
            splicer<span className="text-brand">.ai</span>
          </Link>
          <div className="flex items-center gap-4 text-sm text-white/70">
            {!query && (
              <a href="#how" className="hidden hover:text-white sm:inline">
                How it works
              </a>
            )}
          </div>
        </nav>

        <header className={cn("container", query ? "pt-2" : "pt-10 sm:pt-16")}>
          {query ? (
            <h1 className="font-display text-2xl font-bold tracking-tight sm:text-3xl">
              More Flights, <span className="whitespace-nowrap text-brand">Less Price.</span>
            </h1>
          ) : (
            <div className="max-w-3xl">
              <p className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs font-medium text-white/80">
                <span className="h-1.5 w-1.5 rounded-full bg-brand" /> Self-transfer fares, with the risk scored up front
              </p>
              <h1 className="font-display text-5xl font-bold leading-[0.95] tracking-tight sm:text-7xl">
                More Flights, <span className="whitespace-nowrap text-brand">Less Price.</span>
              </h1>
              <p className="mt-6 max-w-xl text-lg text-white/70">
                We find the airport along your route where splitting the trip into two separate tickets beats the
                regular fare — and tell you how safe the connection is.
              </p>
            </div>
          )}
        </header>
      </div>

      <main className="container -mt-20 space-y-10 pb-20">
        <SearchBar
          key={JSON.stringify(query)}
          initial={query ?? {}}
          initialAirports={{ origin, destination }}
          minDate={today}
        />

        {query && grid && (
          <Suspense key={`grid-${JSON.stringify(query)}`} fallback={<FareGridLoading roundTrip={!!query.return_date} />}>
            <GridSection grid={grid} query={query} />
          </Suspense>
        )}

        {query && (
          <Suspense
            key={`results-${JSON.stringify(query)}`}
            fallback={<Searching origin={origin} destination={destination} roundTrip={!!query.return_date} startedAt={startedAt} />}
          >
            <RegularThenSplits
              quick={quick!}
              full={full!}
              query={query}
              origin={origin}
              destination={destination}
              startedAt={startedAt}
            />
          </Suspense>
        )}

        {!query && (
          <>
            <section aria-labelledby="starters">
              <h2 id="starters" className="mb-3 text-sm font-semibold text-muted-foreground">
                Not sure where to start? Try one, four weeks out
              </h2>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {STARTERS.map((s) => (
                  <Link
                    key={s.from + s.to}
                    href={`/?origin=${s.from}&destination=${s.to}&departure_date=${inFourWeeks}`}
                    className="group rounded-3xl border bg-card p-5 shadow-lift transition-all hover:-translate-y-1 hover:bg-ink hover:text-white hover:shadow-float"
                  >
                    <div className="flex items-center gap-2 font-mono text-sm font-semibold">
                      {s.from}
                      <span className="h-px flex-1 border-t border-dashed border-current opacity-40" />
                      {s.to}
                    </div>
                    <div className="mt-3 font-display text-lg font-semibold leading-tight">
                      {s.fromCity} to {s.toCity}
                    </div>
                    <div className="mt-2 flex items-center gap-1 text-xs text-muted-foreground group-hover:text-brand">
                      Search this route <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-1" aria-hidden />
                    </div>
                  </Link>
                ))}
              </div>
            </section>

            <section id="how" aria-labelledby="how-title" className="scroll-mt-8">
              <h2 id="how-title" className="font-display text-3xl font-bold tracking-tight sm:text-4xl">
                How a splice works
              </h2>
              <ol className="mt-6 grid gap-4 md:grid-cols-3">
                {STEPS.map((s, i) => (
                  <li key={s.title} className="rounded-3xl border bg-card p-6 shadow-lift">
                    <div className="flex items-center justify-between">
                      <span className="grid h-11 w-11 place-items-center rounded-2xl bg-ink text-brand">
                        <s.icon className="h-5 w-5" aria-hidden />
                      </span>
                      <span className="font-mono text-sm text-muted-foreground">0{i + 1}</span>
                    </div>
                    <h3 className="mt-5 font-display text-xl font-semibold leading-snug">{s.title}</h3>
                    <p className="mt-2 text-sm text-muted-foreground">{s.body}</p>
                  </li>
                ))}
              </ol>
              <p className="mt-6 rounded-2xl bg-muted px-4 py-3 text-sm text-muted-foreground">
                <span className="font-semibold text-foreground">The trade-off, plainly:</span> with two separate tickets
                you collect and re-check your bags, and the second airline won&apos;t wait if the first is late. That is
                why every option carries a risk score.
              </p>
            </section>
          </>
        )}
      </main>
    </>
  );
}

/** Regular fares first (inside the searching panel), then the full results replace it. */
async function RegularThenSplits({
  quick,
  full,
  query,
  origin,
  destination,
  startedAt,
}: {
  quick: Promise<QuickFares | null>;
  full: Promise<SearchOutcome>;
  query: SearchParams;
  origin: Airport | null;
  destination: Airport | null;
  startedAt: number;
}) {
  const regular = await quick;
  return (
    <Suspense
      fallback={
        <Searching
          origin={origin}
          destination={destination}
          roundTrip={!!query.return_date}
          startedAt={startedAt}
          regular={regular}
        />
      }
    >
      <Results outcome={full} query={query} />
    </Suspense>
  );
}

/** The full search: rendered on the server and streamed in when it finishes. */
async function Results({ outcome: pending, query }: { outcome: Promise<SearchOutcome>; query: SearchParams }) {
  const outcome = await pending;
  const sandbox = outcome.ok ? outcome.data.meta.inventory_source === "mock" : false;
  return (
    <>
        {outcome && !outcome.ok && (
          <p role="alert" className="rounded-2xl border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
            {outcome.error}
          </p>
        )}

        {outcome?.ok && query && (
          <div className="space-y-10">
            {sandbox && (
              <p className="-mb-4 text-center text-xs text-muted-foreground">
                These are simulated flights and prices. Live inventory needs a Duffel API token.
              </p>
            )}
            {(outcome.data.round_trip_splits.length > 0 ||
              outcome.data.outbound.itineraries.length > 0 ||
              (outcome.data.inbound?.itineraries.length ?? 0) > 0) && <RiskNotice />}
            <PricesChecked at={outcome.data.meta.prices_checked_at ?? null} bag={!!query.checked_bag} />
            {outcome.data.trip && (
              <TripVerdict
                trip={outcome.data.trip}
                oneWays={[
                  { label: "Regular one-way out", r: outcome.data.outbound },
                  { label: "Regular one-way back", r: outcome.data.inbound },
                ].flatMap(({ label, r }) =>
                  r?.baseline ? [{ label, flight: r.baseline, links: r.baseline_links ?? [] }] : [],
                )}
              />
            )}
            <PriceHints hints={outcome.data.price_hints ?? []} />
            {outcome.data.round_trip_splits.length > 0 && (
              <section aria-labelledby="rt-splits" className="space-y-4">
                <div>
                  <div className="theme-dark hero-bg grid items-center gap-4 overflow-hidden rounded-3xl border p-5 sm:grid-cols-[1fr_15rem] sm:p-6 lg:grid-cols-[1fr_22rem]">
                    <h2 id="rt-splits" className="font-display text-2xl font-bold tracking-tight sm:text-3xl">
                      Whole trip options
                      <span className="mt-1 block font-sans text-sm font-normal tracking-normal text-muted-foreground">
                        The regular round trip, and two round-trip tickets through a hub (often the biggest saving)
                      </span>
                    </h2>
                    <RouteMap
                      origin={outcome.data.outbound.origin}
                      destination={outcome.data.outbound.destination}
                      stops={outcome.data.round_trip_splits
                        .map((s) => s.hub)
                        .filter((h, i, all) => all.findIndex((x) => x.iata === h.iata) === i)}
                    />
                  </div>
                </div>
                <RoundTripSplits
                  splits={outcome.data.round_trip_splits}
                  passengers={query.passengers}
                  regular={outcome.data.trip?.round_trip}
                  regularLinks={outcome.data.trip?.links ?? []}
                />
              </section>
            )}
            <DirectionResults
              title="Outbound"
              result={outcome.data.outbound}
              passengers={query.passengers}
              sandbox={sandbox}
              searchId={outcome.data.meta.search_id}
              roundTrip={!!outcome.data.trip}
              showRegular={outcome.data.trip?.verdict === "split" && outcome.data.trip.best_outbound === "one_way"}
            />
            {outcome.data.inbound && (
              <DirectionResults
                title="Return"
                result={outcome.data.inbound}
                passengers={query.passengers}
                sandbox={sandbox}
                searchId={outcome.data.meta.search_id}
                roundTrip={!!outcome.data.trip}
                showRegular={outcome.data.trip?.verdict === "split" && outcome.data.trip.best_inbound === "one_way"}
              />
            )}
            {!outcome.data.inbound && (
              <WatchForm
                origin={query.origin}
                destination={query.destination}
                date={query.departure_date}
                passengers={query.passengers}
                checkedBag={query.checked_bag}
                nationality={query.nationality}
              />
            )}
          </div>
        )}

    </>
  );
}

/** The flexible-dates grid: arrives in a few seconds, independently of the split search. */
async function GridSection({ grid, query }: { grid: Promise<FareGrid | null>; query: SearchParams }) {
  const g = await grid;
  if (!g || !g.cells.length) return null;
  return <FareGridView grid={g} query={query} />;
}
