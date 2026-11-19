import { CheckCircle2, Scale } from "lucide-react";
import { BookButtons, NoSpliceBanner } from "@/components/regular-ticket";
import { FlightRow } from "@/components/flight-row";
import { cn, money } from "@/lib/utils";
import type { BookingLink, FlightOffer, TripSummary } from "@/lib/types";

/**
 * Return searches: the whole-trip answer, before any per-direction detail.
 * Compares the regular round-trip ticket, two regular one-ways and the best
 * combination using splits, and says plainly which one to buy.
 */
export function TripVerdict({
  trip,
  oneWays = [],
}: {
  trip: TripSummary;
  /** The two regular one-way tickets, shown when buying them separately is cheapest. */
  oneWays?: { label: string; flight: FlightOffer; links: BookingLink[] }[];
}) {
  const cur = trip.currency;
  const splitWins = trip.verdict === "split" || trip.verdict === "round_trip_split";
  const rows = [
    { key: "round_trip", label: "Regular round-trip ticket", value: trip.round_trip?.price ?? null },
    { key: "one_ways", label: "Two regular one-way tickets", value: trip.one_ways_total },
    {
      key: "split",
      label: "Best with one-way splits",
      value: trip.verdict === "split" ? trip.best_total : trip.best_split_total,
      note: trip.fee_per_split > 0 ? `+ ${money(trip.verdict === "split" ? trip.fees : trip.fee_per_split, cur)} fee` : undefined,
    },
    {
      key: "round_trip_split",
      label: "Best with round-trip splits",
      value: trip.best_round_trip_split,
      note: trip.fee_per_split > 0 && trip.best_round_trip_split !== null ? `+ ${money(trip.fee_per_split, cur)} fee` : undefined,
    },
  ];
  const regular = trip.baseline_kind === "round_trip" ? "the regular round-trip ticket" : "two regular one-way tickets";
  const lossBy =
    trip.best_split_total !== null && trip.baseline !== null
      ? trip.best_split_total + trip.fee_per_split - trip.baseline
      : null;
  const net = trip.savings - trip.fees;
  const sentence = splitWins
    ? trip.fees > 0
      ? `${money(trip.savings, cur)} below ${regular} at ${money(trip.baseline ?? 0, cur)}, minus ${money(trip.fees, cur)} in Splicer fees.`
      : `Compared with ${regular} at ${money(trip.baseline ?? 0, cur)}.`
    : trip.verdict === "no_fares"
      ? trip.message
      : lossBy !== null && lossBy > 0
        ? `It costs ${money(trip.baseline ?? 0, cur)}. The cheapest trip using a split would cost ${money(lossBy, cur)} more, including our fee.`
        : `It costs ${money(trip.baseline ?? 0, cur)}. We couldn't find a split that makes this trip cheaper, so the regular ${trip.baseline_kind === "round_trip" ? "ticket" : "tickets"} below ${trip.baseline_kind === "round_trip" ? "is" : "are"} your best option.`;
  const max = Math.max(...rows.map((r) => r.value ?? 0), 1);
  const winner = trip.verdict;

  const title =
    trip.verdict === "split"
      ? `Splitting saves ${money(trip.savings, cur)} on the whole trip`
      : trip.verdict === "round_trip"
        ? "Book the regular round trip"
        : trip.verdict === "one_ways"
          ? "Book two regular one-way tickets"
          : "No fares to compare";

  return (
    <section
      aria-labelledby="trip-verdict"
      className={cn(
        "rise overflow-hidden rounded-[1.75rem] border shadow-lift",
        splitWins ? "border-brand bg-ink text-white" : trip.verdict === "no_fares" ? "bg-card" : "border-destructive/30 bg-card",
      )}
    >
      {!splitWins && trip.verdict !== "no_fares" && (
        <NoSpliceBanner text="No splice found: no split makes this trip cheaper than buying it the regular way" />
      )}
      <div className="grid gap-6 p-6 sm:p-8 lg:grid-cols-[1fr_1.1fr]">
        <div>
          <div
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.12em]",
              splitWins ? "bg-brand text-ink" : "bg-muted text-muted-foreground",
            )}
          >
            <Scale className="h-3 w-3" aria-hidden /> Whole trip
          </div>
          <h2 id="trip-verdict" className="mt-3 font-display text-2xl font-bold tracking-tight sm:text-3xl">
            {splitWins ? (
              <>
                Splitting saves <span className="text-brand">{money(net, cur)}</span> on the whole trip
                {trip.fees > 0 ? " after fees" : ""}
              </>
            ) : (
              title
            )}
          </h2>
          <p className={cn("mt-2 text-sm", splitWins ? "text-white/70" : "text-muted-foreground")}>{sentence}</p>
          {trip.hidden_not_cheaper > 0 && (
            <p className={cn("mt-2 text-xs", splitWins ? "text-white/50" : "text-muted-foreground")}>
              {trip.hidden_not_cheaper} split{trip.hidden_not_cheaper > 1 ? "s were" : " was"} cheaper in one
              direction but not for the whole trip, so {trip.hidden_not_cheaper > 1 ? "they are" : "it is"} hidden.
            </p>
          )}
        </div>

        <dl className="space-y-3 self-center">
          {rows.filter((r) => r.key !== "round_trip_split" || r.value !== null).map((r) => {
            const on = r.key === winner;
            return (
              <div key={r.key}>
                <div className="flex items-baseline justify-between gap-3 text-sm">
                  <dt className={cn("flex items-center gap-1.5", on ? "font-semibold" : splitWins ? "text-white/60" : "text-muted-foreground")}>
                    {on && <CheckCircle2 className={cn("h-4 w-4", splitWins ? "text-brand" : "text-risk-low")} aria-hidden />}
                    {r.label}
                  </dt>
                  <dd className="font-mono tabular-nums">
                    {r.value === null ? (
                      <span className={splitWins ? "text-white/40" : "text-muted-foreground"}>not available</span>
                    ) : (
                      <>
                        <span className={cn(on && "text-base font-semibold")}>{money(r.value, cur)}</span>
                        {r.note && <span className={cn("ml-1 text-xs", splitWins ? "text-white/50" : "text-muted-foreground")}>{r.note}</span>}
                      </>
                    )}
                  </dd>
                </div>
                <div className={cn("mt-1 h-2 overflow-hidden rounded-full", splitWins ? "bg-white/10" : "bg-muted")}>
                  {r.value !== null && (
                    <div
                      className={cn(
                        "h-full rounded-full",
                        on ? (splitWins ? "bg-brand" : "bg-risk-low") : splitWins ? "bg-white/30" : "bg-foreground/20",
                      )}
                      style={{ width: `${Math.max(4, (100 * r.value) / max)}%` }}
                    />
                  )}
                </div>
              </div>
            );
          })}
        </dl>
      </div>

      {trip.verdict === "one_ways" && oneWays.length > 0 && (
        <div className="space-y-5 border-t bg-muted/40 p-6 sm:p-8">
          {oneWays.map((o) => (
            <div key={o.label} className="space-y-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="font-display text-lg font-semibold">{o.label}</h3>
                <span className="font-mono text-xl font-semibold tabular-nums">{money(o.flight.price, o.flight.currency)}</span>
              </div>
              <FlightRow flight={o.flight} />
              <BookButtons links={o.links} />
            </div>
          ))}
        </div>
      )}

      {trip.verdict === "round_trip" && trip.round_trip && (
        <div className="space-y-4 border-t bg-muted/40 p-6 sm:p-8">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="font-display text-lg font-semibold">The round-trip ticket</h3>
            <span className="font-mono text-xl font-semibold tabular-nums">
              {money(trip.round_trip.price, trip.round_trip.currency)}
            </span>
          </div>
          <FlightRow flight={trip.round_trip.outbound} label="Out" />
          <FlightRow flight={trip.round_trip.inbound} label="Back" />
          <BookButtons links={trip.links} />
        </div>
      )}
    </section>
  );
}
