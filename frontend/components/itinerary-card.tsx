"use client";

import { useState } from "react";
import { ChevronDown, Clock, Info, Luggage, MoonStar, Sparkles } from "lucide-react";
import { CheckoutPanel } from "@/components/checkout-panel";
import { ConvenienceBadge } from "@/components/convenience-badge";
import { FlightRow } from "@/components/flight-row";
import { RiskBadge } from "@/components/risk-badge";
import { SellerCheck } from "@/components/seller-check";
import { UnlockPanel } from "@/components/unlock-panel";
import { cn, duration, money, stay } from "@/lib/utils";
import { airAndGround, timeline } from "@/lib/timeline";
import type { FlightOffer, Itinerary } from "@/lib/types";

export function DirectCard({ flight, oneWayOnly }: { flight: FlightOffer; oneWayOnly?: boolean }) {
  return (
    <div className="flex flex-col gap-4 rounded-3xl border border-dashed bg-card/60 p-5 sm:flex-row sm:items-center">
      <div className="sm:w-40">
        <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
          {oneWayOnly ? "Regular one-way" : "The fare to beat"}
        </div>
        <div className="font-display text-lg font-semibold">{flight.stops === 0 ? "One ticket, nonstop" : "One ticket"}</div>
      </div>
      <div className="flex-1">
        <FlightRow flight={flight} muted />
      </div>
      <div className="sm:w-36 sm:text-right">
        <div className="font-mono text-2xl font-semibold tabular-nums">{money(flight.price, flight.currency)}</div>
        <div className="text-xs text-muted-foreground">
          {flight.stops === 0 ? "regular fare" : "airline-protected connection"}
        </div>
      </div>
    </div>
  );
}

export function ItineraryCard({
  itinerary: it,
  passengers,
  sandbox,
  searchId,
  best,
  delay = 0,
  otherLabel = "Other way",
}: {
  itinerary: Itinerary;
  passengers: number;
  sandbox: boolean;
  searchId?: string | null;
  best?: boolean;
  delay?: number;
  /** Return searches: what the other direction is called ("Return" / "Outbound"). */
  otherLabel?: string;
}) {
  const [details, setDetails] = useState(false);
  const [booking, setBooking] = useState(false);
  const visaTone =
    it.visa?.status === "ok"
      ? "text-risk-low"
      : it.visa?.status === "blocked"
        ? "text-destructive"
        : "text-risk-medium";
  const [leg1, leg2] = it.legs;
  const stopover = it.stop_nights >= 1;
  const time = airAndGround(
    timeline([
      { flight: leg1, ticket: "t1" },
      { flight: it.legs[it.legs.length - 1], ticket: "t2" },
    ]).steps,
  );

  return (
    <article
      className={cn(
        "rise overflow-hidden rounded-3xl border bg-card shadow-lift transition-shadow hover:shadow-float",
        best && "ring-2 ring-brand ring-offset-2 ring-offset-background",
      )}
      style={{ animationDelay: `${delay}ms` }}
    >
      <div className="grid lg:grid-cols-[1fr_18rem]">
        <div className="space-y-4 p-5 sm:p-6">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <h3 className="font-display text-xl font-semibold tracking-tight">
              via {it.waypoint.city}{" "}
              <span className="font-mono text-sm font-medium text-muted-foreground">{it.waypoint.iata}</span>
            </h3>
            <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs font-semibold">{it.stop_label}</span>
            {best && (
              <span className="inline-flex items-center gap-1 rounded-full bg-brand px-2.5 py-0.5 text-xs font-semibold text-ink">
                <Sparkles className="h-3 w-3" aria-hidden /> Best saving
              </span>
            )}
            <div className="flex flex-wrap gap-2 sm:ml-auto">
              <RiskBadge risk={it.risk} />
              {it.convenience && <ConvenienceBadge c={it.convenience} />}
            </div>
          </div>

          <FlightRow flight={leg1} label="Ticket 1" />

          {/* The splice: where one ticket ends and the next begins. */}
          <div className="flex items-center gap-3">
            <span className="h-px flex-1 border-t border-dashed border-foreground/25" />
            <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-0.5 rounded-2xl bg-muted px-3.5 py-1.5 text-xs">
              <span className="flex items-center gap-1.5 font-semibold">
                {stopover ? <MoonStar className="h-3.5 w-3.5" aria-hidden /> : <Clock className="h-3.5 w-3.5" aria-hidden />}
                {stopover
                  ? `${stay(it.layover_minutes)} in ${it.waypoint.city}`
                  : `${duration(it.layover_minutes)} in ${it.waypoint.city}`}
              </span>
              <span className="flex items-center gap-1.5 text-muted-foreground">
                <Luggage className="h-3.5 w-3.5" aria-hidden />
                {stopover ? "Collect bags · hotel not included" : "Collect and re-check bags"}
              </span>
            </div>
            <span className="h-px flex-1 border-t border-dashed border-foreground/25" />
          </div>

          <FlightRow flight={leg2} label="Ticket 2" />

          <div>
            <button
              type="button"
              onClick={() => setDetails((v) => !v)}
              aria-expanded={details}
              className="inline-flex items-center gap-1 text-xs font-semibold text-muted-foreground hover:text-foreground"
            >
              {duration(time.flying)} flying + {duration(time.ground)} layovers · trip details
              <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", details && "rotate-180")} aria-hidden />
            </button>
            {details && (
              <div className="mt-3 grid gap-3 rounded-2xl bg-muted/60 p-4 text-xs sm:grid-cols-2">
                <div>
                  <div className="mb-1 font-semibold">
                    Why safety is {it.risk.safety.toFixed(1)}/10
                  </div>
                  <ul className="space-y-1 text-muted-foreground">
                    {it.risk.reasons.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                    {!stopover && !it.risk.transfer_steps?.length && (
                      <li>Minimum connection time here is {duration(it.mct_minutes)}</li>
                    )}
                  </ul>
                  {!stopover && !!it.risk.transfer_steps?.length && (
                    <>
                      <div className="mb-1 mt-3 font-semibold">
                        Your transfer in {it.waypoint.city}: about {duration(it.risk.transfer_minutes ?? 0)}
                      </div>
                      <ul className="space-y-1 text-muted-foreground">
                        {it.risk.transfer_steps.map((t) => (
                          <li key={t.label} className="flex justify-between gap-3">
                            <span>{t.label}</span>
                            <span className="tabular-nums">
                              {t.minutes} min{t.slow_minutes > t.minutes ? ` (up to ${t.slow_minutes})` : ""}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </>
                  )}
                </div>
                <div>
                  <div className="mb-1 font-semibold">Good to know</div>
                  <ul className="space-y-1 text-muted-foreground">
                    {it.visa && (
                      <li className={visaTone}>
                        <Info className="mr-1 inline h-3.5 w-3.5" aria-hidden />
                        Entry at {it.waypoint.city}: {it.visa.note}
                      </li>
                    )}
                    {it.notices.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </div>
                {it.convenience && (
                  <div className="sm:col-span-2">
                    <div className="mb-1 font-semibold">
                      Why ease is {it.convenience.ease.toFixed(1)}/10 ({it.convenience.label})
                      {it.convenience.saving_per_extra_hour != null && (
                        <span className="font-normal text-muted-foreground">
                          {" "}
                          · you save {money(it.convenience.saving_per_extra_hour, it.currency)} for each extra hour
                        </span>
                      )}
                    </div>
                    <ul className="space-y-1 text-muted-foreground">
                      {it.convenience.factors.map((f) => (
                        <li key={f.label} className="flex justify-between gap-3">
                          <span>{f.label}</span>
                          <span className="tabular-nums">−{(f.points / 10).toFixed(1)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {it.value && (
                  <div className="sm:col-span-2">
                    <div className="mb-1 font-semibold">
                      Real saving: {money(it.value.real_saving, it.currency)}
                    </div>
                    <ul className="space-y-1 text-muted-foreground">
                      <li className="flex justify-between gap-3">
                        <span>You save on tickets{it.service_fee ? " (after Splicer's fee)" : ""}</span>
                        <span className="tabular-nums">{money(it.value.saving, it.currency)}</span>
                      </li>
                      <li className="flex justify-between gap-3">
                        <span>Expected cost if the connection breaks</span>
                        <span className="tabular-nums">−{money(it.value.risk_cost, it.currency)}</span>
                      </li>
                      <li className="flex justify-between gap-3">
                        <span>Hassle (night stops, early hours, bags, passport control)</span>
                        <span className="tabular-nums">−{money(it.value.hassle_cost, it.currency)}</span>
                      </li>
                      <li className="flex justify-between gap-3">
                        <span>Extra travel time, at $10 an hour (a night's sleep on a next-day stop is free)</span>
                        <span className="tabular-nums">−{money(it.value.time_cost, it.currency)}</span>
                      </li>
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Price stub, torn-ticket style. */}
        <aside className="relative flex flex-col gap-4 border-t border-dashed border-white/25 bg-ink p-5 text-white sm:p-6 lg:border-l lg:border-t-0">
          <span className="absolute -left-3 -top-3 h-6 w-6 rounded-full bg-background" aria-hidden />
          <span
            className="absolute -right-3 -top-3 h-6 w-6 rounded-full bg-background lg:-bottom-3 lg:-left-3 lg:right-auto lg:top-auto"
            aria-hidden
          />
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-white/60">
              {it.trip ? "Whole trip saves" : "You save"}
            </div>
            <div className="flex items-baseline gap-2">
              <span className="font-display text-4xl font-bold tracking-tight text-brand">
                {money(it.net_savings, it.currency)}
              </span>
              <span className="font-mono text-sm text-brand/80">−{it.savings_pct}%</span>
            </div>
            {it.value && !it.trip && (
              <div
                className="mt-1 text-xs text-white/70"
                title="The saving minus the expected cost of a missed connection, the hassle and the extra travel time"
              >
                Real saving after risk &amp; hassle:{" "}
                <span className={cn("font-mono font-semibold", it.value.real_saving > 0 ? "text-white" : "text-red-300")}>
                  {money(it.value.real_saving, it.currency)}
                </span>
              </div>
            )}
          </div>
          {it.trip ? (
            <dl className="space-y-1.5 text-sm">
              <div className="flex justify-between gap-3">
                <dt className="text-white/60">
                  {it.trip.baseline_kind === "round_trip" ? "Regular round trip" : "Two regular one-ways"}
                </dt>
                <dd className="font-mono tabular-nums text-white/60 line-through">{money(it.trip.baseline, it.currency)}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-white/60">This way, 2 tickets</dt>
                <dd className="font-mono tabular-nums text-white/80">{money(it.spliced_price, it.currency)}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-white/60">
                  {otherLabel}, {it.trip.other_kind === "split" ? "best split" : "regular one-way"}
                </dt>
                <dd className="font-mono tabular-nums text-white/80">{money(it.trip.other_direction, it.currency)}</dd>
              </div>
              <div className="flex items-baseline justify-between gap-3 border-t border-white/15 pt-2">
                <dt className="font-semibold">
                  Whole trip{passengers > 1 ? <span className="font-normal text-white/60"> · {passengers} travellers</span> : null}
                </dt>
                <dd className="font-mono text-xl font-semibold tabular-nums">{money(it.trip.total, it.currency)}</dd>
              </div>
            </dl>
          ) : (
            <dl className="space-y-1.5 text-sm">
              <div className="flex justify-between gap-3">
                <dt className="text-white/60">Regular fare</dt>
                <dd className="font-mono tabular-nums text-white/60 line-through">{money(it.direct_price, it.currency)}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-white/60">Ticket 1 + Ticket 2</dt>
                <dd className="font-mono tabular-nums text-white/80">
                  {money(leg1.price, it.currency)} + {money(leg2.price, it.currency)}
                </dd>
              </div>
              <div className="flex items-baseline justify-between gap-3 border-t border-white/15 pt-2">
                <dt className="font-semibold">
                  You pay{passengers > 1 ? <span className="font-normal text-white/60"> · {passengers} travellers</span> : null}
                </dt>
                <dd className="font-mono text-xl font-semibold tabular-nums">{money(it.spliced_price, it.currency)}</dd>
              </div>
            </dl>
          )}
          {it.service_fee > 0 && (
            <p className="text-xs text-white/60">
              {it.trip && it.trip.other_fee > 0
                ? `After our fees (${money(it.service_fee, it.currency)} for each split) you still save `
                : `After our ${money(it.service_fee, it.currency)} fee you still save `}
              <span className="font-semibold text-white">{money(it.savings_after_fee, it.currency)}</span>.
            </p>
          )}
          <div className="mt-auto space-y-2">
            <UnlockPanel itinerary={it} searchId={searchId} sandbox={sandbox} />
            {leg1.source !== "ignav" && !booking && (
              <button
                type="button"
                onClick={() => setBooking(true)}
                className="w-full text-center text-xs text-white/60 underline-offset-4 hover:text-white hover:underline"
              >
                Or book both tickets here (beta)
              </button>
            )}
          </div>
        </aside>
      </div>

      <div className="border-t bg-muted/30 p-4 sm:p-5">
        <SellerCheck
          tickets={[
            { label: `Ticket 1 · ${leg1.origin} → ${leg1.destination}`, offerId: leg1.id, flight: leg1 },
            { label: `Ticket 2 · ${it.legs[it.legs.length - 1].origin} → ${it.legs[it.legs.length - 1].destination}`, offerId: it.legs[it.legs.length - 1].id, flight: it.legs[it.legs.length - 1] },
          ]}
        />
      </div>

      {booking && (
        <div className="border-t bg-muted/40 p-5 sm:p-6">
          <CheckoutPanel itinerary={it} passengers={passengers} sandbox={sandbox} startOpen onClose={() => setBooking(false)} />
        </div>
      )}
    </article>
  );
}
