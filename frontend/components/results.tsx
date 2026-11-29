"use client";

import { useMemo, useState } from "react";
import { ArrowRight, CheckCircle2, ShieldCheck, XCircle } from "lucide-react";
import { ItineraryCard } from "@/components/itinerary-card";
import { RouteArc } from "@/components/route-arc";
import { ScorePill } from "@/components/score-pill";
import { FlightRow } from "@/components/flight-row";
import { BookButtons, RegularTicketCard } from "@/components/regular-ticket";
import { OptionRow, Tag, airlinesOf, type Journey } from "@/components/option-row";
import { ResultsToolbar, useSortFilter, type Facets } from "@/components/results-toolbar";
import { SellerCheck } from "@/components/seller-check";
import { cn, duration, localTime, money, stay } from "@/lib/utils";
import { airAndGround, timeline } from "@/lib/timeline";
import type {
  Airport,
  BookingLink,
  ConvenienceScore,
  DirectionResult,
  FlightOffer,
  Itinerary,
  RiskAssessment,
} from "@/lib/types";

const PAGE = 8;

type Row =
  | { kind: "split"; id: string; it: Itinerary }
  | { kind: "regular"; id: string; flight: FlightOffer; tag: string };

function stopsText(f: FlightOffer) {
  if (f.stops === 0) return "Nonstop";
  return `${f.stops} stop${f.stops > 1 ? "s" : ""}${f.via?.length ? ` · ${f.via.join(", ")}` : ""}`;
}

/** Short chip text for a split's price trick; the full sentence is the chip's tooltip. */
function trickLabel(t: string) {
  const code = t.match(/\(([A-Z]{3})\)$/)?.[1];
  if (t.startsWith("Leaves from")) return `From ${code ?? "nearby airport"}`;
  if (t.startsWith("Lands at")) return `Into ${code ?? "nearby airport"}`;
  if (t.startsWith("Positioning")) return `Positioning via ${code ?? "gateway"}`;
  return t;
}

export function regularJourney(f: FlightOffer): Journey {
  return {
    departs: f.departs_local,
    arrives: f.arrives_local,
    from: f.origin,
    to: f.destination,
    minutes: f.duration_minutes,
    how: `${stopsText(f)} · one ticket`,
    steps: timeline([{ flight: f, ticket: "one" }]).steps,
  };
}

function splitJourney(it: Itinerary): Journey {
  const [a, b] = [it.legs[0], it.legs[it.legs.length - 1]];
  const wait = it.stop_nights >= 1 ? `overnight, ${stay(it.layover_minutes)}` : `${duration(it.layover_minutes)} change`;
  return {
    departs: a.departs_local,
    arrives: b.arrives_local,
    from: a.origin,
    to: b.destination,
    minutes: it.total_duration_minutes,
    how: `2 tickets, split in ${it.waypoint.city} (${wait})`,
    steps: timeline([
      { flight: a, ticket: "t1" },
      { flight: b, ticket: "t2" },
    ]).steps,
  };
}

/** Waits under 4 hours are offered, but called out: less slack if the first flight is late. */
const QUICK_MINUTES = 4 * 60;

function splitKind(it: Itinerary) {
  if (it.stop_nights >= 1) return "Overnight split";
  return it.layover_minutes < QUICK_MINUTES ? "Quick-connection split" : "Same-day split";
}

/** Compact safety rating for list rows: "Safety 8.6", coloured green to red. */
export function RiskTag({ risk }: { risk: RiskAssessment }) {
  return <ScorePill compact name="Safety" value={risk.safety} tone={risk.safety_tone} label={risk.safety_label} />;
}

/** Compact ease rating for list rows. */
export function EaseTag({ c }: { c: ConvenienceScore }) {
  return <ScorePill compact name="Ease" value={c.ease} tone={c.ease_tone} label={c.label} />;
}

function facets(r: Row): Facets {
  if (r.kind === "regular") {
    const f = r.flight;
    return {
      price: f.price,
      currency: f.currency,
      minutes: f.duration_minutes,
      ...airAndGround(timeline([{ flight: f, ticket: "one" }]).steps),
      safety: 100,
      departs: f.departs_local,
      arrives: f.arrives_local,
      airlines: airlinesOf([f]),
      stop: { code: "-", label: "No split" },
      kind: "Regular ticket",
      simulated: f.source === "mock",
    };
  }
  const it = r.it;
  return {
    price: it.spliced_price,
    currency: it.currency,
    minutes: it.total_duration_minutes,
    ...airAndGround(
      timeline([
        { flight: it.legs[0], ticket: "t1" },
        { flight: it.legs[it.legs.length - 1], ticket: "t2" },
      ]).steps,
    ),
    safety: it.risk.safety * 10,
    departs: it.legs[0].departs_local,
    arrives: it.legs[it.legs.length - 1].arrives_local,
    airlines: airlinesOf(it.legs),
    stop: { code: it.waypoint.iata, label: it.waypoint.city },
    kind: splitKind(it),
    simulated: it.legs.some((l) => l.source === "mock"),
    effective: it.value?.effective_price,
    airportNight: !!it.convenience?.airport_night,
  };
}

/** The plain ticket, opened: flights and where to buy it. */
export function RegularDetails({ flight, links, note }: { flight: FlightOffer; links: BookingLink[]; note?: string }) {
  return (
    <div className="space-y-4 rounded-2xl border bg-card p-4 sm:p-5">
      <FlightRow flight={flight} />
      <SellerCheck tickets={[{ label: "This ticket", offerId: flight.id, flight }]} className="bg-muted/30" />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <BookButtons links={links} />
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <ShieldCheck className="h-4 w-4 text-risk-low" aria-hidden />
          {note ?? "One ticket: if a flight is late, the airline rebooks you."}
        </p>
      </div>
    </div>
  );
}

export function DirectionResults({
  title,
  result,
  passengers,
  sandbox,
  searchId,
  roundTrip = false,
  showRegular = true,
}: {
  title: string;
  result: DirectionResult;
  passengers: number;
  sandbox: boolean;
  searchId?: string | null;
  /** Part of a return search: savings are whole-trip figures. */
  roundTrip?: boolean;
  /** Return searches: whether this direction's regular ticket is part of the best trip. */
  showRegular?: boolean;
}) {
  const { origin, destination, baseline, waypoints_considered: waypoints } = result;
  const [limit, setLimit] = useState(PAGE);
  const best = result.itineraries[0];
  const noSplit = !!baseline && result.itineraries.length === 0;

  const rows = useMemo<Row[]>(() => {
    const out: Row[] = result.itineraries.map((it) => ({ kind: "split", id: it.id, it }));
    if (baseline && out.length) {
      out.push({ kind: "regular", id: `reg-${baseline.id}`, flight: baseline, tag: "Price to beat" });
      for (const a of result.alternatives ?? []) out.push({ kind: "regular", id: `reg-${a.flight.id}`, flight: a.flight, tag: a.tag });
    }
    return out;
  }, [result.itineraries, result.alternatives, baseline]);
  const sf = useSortFilter(rows, facets);
  const shown = sf.shown.slice(0, limit);

  const priced = waypoints.filter((w) => w.priced);
  // Distinct split points, best first, for the route map.
  const stops: Airport[] = [];
  for (const i of result.itineraries) if (!stops.some((s) => s.iata === i.waypoint.iata)) stops.push(i.waypoint);
  const checked = priced.map((w) => `${w.airport.city} (${w.airport.iata})`);
  const when = localTime(`${result.date}T`).date;

  if (noSplit && roundTrip) {
    // The whole-trip box above already says what to buy; only repeat this ticket if it's part of the answer.
    if (!showRegular) return null;
    return (
      <section className="space-y-3">
        <Header title={title} when={when} origin={origin.city} destination={destination.city} />
        <RegularTicketCard
          flight={baseline}
          links={result.baseline_links ?? []}
          alternatives={result.alternatives ?? []}
          title={`Book a regular one-way ${title === "Outbound" ? "out" : "back"}`}
          banner={`No splice found ${title === "Outbound" ? "on the way out" : "on the way back"}`}
          reason={`No split this way makes the whole trip cheaper, so the plain ticket on ${when} is the best part of the deal.`}
          checked={checked}
        />
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <Header
        title={title}
        when={when}
        origin={origin.city}
        destination={destination.city}
        map={<RouteMap origin={origin} destination={destination} stops={stops} />}
        summary={
          best ? (
            <span className="inline-flex items-center gap-1.5 font-semibold text-risk-low">
              <CheckCircle2 className="h-4 w-4" aria-hidden />
              Best split saves {money(best.net_savings, best.currency)}
              {best.trip ? " on the whole trip" : ` on the ${money(best.direct_price, best.currency)} regular fare`}
            </span>
          ) : !baseline ? (
            <span className="text-muted-foreground">No regular fare found for this date.</span>
          ) : roundTrip ? (
            <span className="text-muted-foreground">No split this way makes the whole trip cheaper.</span>
          ) : (
            <span className="inline-flex items-center gap-1.5 font-semibold text-destructive">
              <XCircle className="h-4 w-4" aria-hidden /> No splice found for this date
            </span>
          )
        }
      />

      {noSplit ? (
        <RegularTicketCard
          flight={baseline}
          links={result.baseline_links ?? []}
          alternatives={result.alternatives ?? []}
          reason={
            checked.length === 0
              ? `This trip is too short or direct to split at another airport, so here is the cheapest regular ticket on ${when}.`
              : `Splitting this trip into separate tickets wouldn't save you money on ${when}, so here is the cheapest regular ticket we found.`
          }
          checked={checked}
        />
      ) : !baseline ? (
        <p className="rounded-2xl border bg-card p-5 text-sm text-muted-foreground">
          No single-ticket fare was found for this route and date, so there is nothing to compare against.
        </p>
      ) : (
        <>
          <ResultsToolbar
            state={sf}
            times={[
              { field: "departs", title: `Leaves ${origin.city}` },
              { field: "arrives", title: `Arrives in ${destination.city}` },
            ]}
            stopTitle="Split city"
          />

          <div className="space-y-2.5" key={sf.sort}>
            {shown.map((r) =>
              r.kind === "split" ? (
                <OptionRow
                  key={r.id}
                  airlines={airlinesOf(r.it.legs)}
                  journeys={[splitJourney(r.it)]}
                  price={r.it.spliced_price}
                  currency={r.it.currency}
                  simulated={r.it.legs.some((l) => l.source === "mock")}
                  highlight={best?.id === r.it.id}
                  priceNote={
                    <span className="font-semibold text-risk-low">
                      Save {money(r.it.net_savings, r.it.currency)}
                      {r.it.trip ? " on trip" : ""}
                    </span>
                  }
                  tags={
                    <>
                      {best?.id === r.it.id && <Tag tone="info">Biggest saving</Tag>}
                      <RiskTag risk={r.it.risk} />
                      {r.it.convenience && <EaseTag c={r.it.convenience} />}
                      {splitKind(r.it) === "Quick-connection split" && <Tag tone="warn">Quick connection</Tag>}
                      {(r.it.tricks ?? []).map((t) => (
                        <span key={t} title={t}>
                          <Tag tone="info">{trickLabel(t)}</Tag>
                        </span>
                      ))}
                    </>
                  }
                >
                  <ItineraryCard
                    itinerary={r.it}
                    passengers={passengers}
                    sandbox={sandbox}
                    searchId={searchId}
                    otherLabel={title === "Outbound" ? "Return" : "Outbound"}
                  />
                </OptionRow>
              ) : (
                <OptionRow
                  key={r.id}
                  airlines={airlinesOf([r.flight])}
                  journeys={[regularJourney(r.flight)]}
                  price={r.flight.price}
                  currency={r.flight.currency}
                  simulated={r.flight.source === "mock"}
                  priceNote={<span className="text-muted-foreground">Regular ticket</span>}
                  tags={
                    <>
                      <Tag>{r.tag}</Tag>
                      <Tag tone="good">No self-transfer</Tag>
                    </>
                  }
                >
                  <RegularDetails
                    flight={r.flight}
                    links={
                      r.flight.origin === result.origin.iata && r.flight.destination === result.destination.iata
                        ? (result.baseline_links ?? [])
                        : []
                    }
                  />
                </OptionRow>
              ),
            )}
          </div>

          {sf.shown.length > limit && (
            <button
              type="button"
              onClick={() => setLimit((n) => n + PAGE)}
              className="w-full rounded-2xl border bg-card py-3 text-sm font-semibold transition-colors hover:bg-muted"
            >
              Show {Math.min(PAGE, sf.shown.length - limit)} more · {sf.shown.length - limit} left
            </button>
          )}
        </>
      )}

      {result.hidden_by_visa > 0 && (
        <p className="text-xs text-muted-foreground">
          {result.hidden_by_visa} cheaper option{result.hidden_by_visa > 1 ? "s were" : " was"} hidden because your
          passport needs a visa at the stop.
        </p>
      )}

      {waypoints.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer font-semibold hover:text-foreground">How we searched</summary>
          <p className="mt-1.5">
            {Math.round(result.distance_km).toLocaleString("en-US")} km trip. We shortlisted {waypoints.length} airports to
            split at, priced {priced.length} of them ({checked.join(", ") || "none"}) and checked{" "}
            {result.combinations_evaluated.toLocaleString("en-US")} ticket pairings.
          </p>
        </details>
      )}
    </section>
  );
}

/** The trip as an arc, with the split cities placed along it. */
export function RouteMap({ origin, destination, stops }: { origin: Airport; destination: Airport; stops: Airport[] }) {
  return (
    <div className="w-full">
      <RouteArc origin={origin} destination={destination} stops={stops} className="w-full" />
      <div className="-mt-1 flex justify-between px-[3%] font-mono text-xs font-semibold text-muted-foreground">
        <span>{origin.iata}</span>
        <span>{destination.iata}</span>
      </div>
    </div>
  );
}

function Header({
  title,
  when,
  origin,
  destination,
  summary,
  map,
}: {
  title: string;
  when: string;
  origin: string;
  destination: string;
  summary?: React.ReactNode;
  map?: React.ReactNode;
}) {
  return (
    <header className="theme-dark hero-bg grid items-center gap-4 overflow-hidden rounded-3xl border p-5 sm:grid-cols-[1fr_15rem] sm:p-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
          {title} · {when}
        </p>
        <h2 className="flex items-center gap-2 font-display text-2xl font-bold tracking-tight sm:text-3xl">
          {origin} <ArrowRight className={cn("h-5 w-5 text-muted-foreground")} aria-hidden /> {destination}
        </h2>
        {summary && <p className="text-sm">{summary}</p>}
      </div>
      {map}
    </header>
  );
}
