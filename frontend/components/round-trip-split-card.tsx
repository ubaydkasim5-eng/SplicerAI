"use client";

import { useMemo, useState } from "react";
import { CalendarClock, ChevronDown, Clock, ExternalLink, Luggage, Repeat2 } from "lucide-react";
import { FlightRow } from "@/components/flight-row";
import { OptionRow, Tag, airlinesOf, type Journey } from "@/components/option-row";
import { RiskTag, regularJourney } from "@/components/results";
import { BookButtons } from "@/components/regular-ticket";
import { ResultsToolbar, useSortFilter, type Facets } from "@/components/results-toolbar";
import { RiskBadge } from "@/components/risk-badge";
import { RiskConsent } from "@/components/risk-consent";
import { cn, duration, money, stay } from "@/lib/utils";
import type { BookingLink, RoundTripSplice, TripFare } from "@/lib/types";

const minutes = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60000);

type RtRow = { kind: "split"; id: string; s: RoundTripSplice } | { kind: "regular"; id: string; fare: TripFare };

function journeys(r: RtRow): Journey[] {
  if (r.kind === "regular") return [regularJourney(r.fare.outbound), regularJourney(r.fare.inbound)];
  const a = r.s.to_hub;
  const b = r.s.hub_to_destination;
  const hub = r.s.hub.city;
  return [
    {
      departs: a.outbound.departs_local,
      arrives: b.outbound.arrives_local,
      from: a.outbound.origin,
      to: b.outbound.destination,
      minutes: minutes(a.outbound.departs_at, b.outbound.arrives_at),
      how: `via ${hub}, ${r.s.outbound_layover_minutes >= 24 * 60 ? stay(r.s.outbound_layover_minutes) : duration(r.s.outbound_layover_minutes)} change`,
      segments: [
        { kind: "ticket1", minutes: a.outbound.duration_minutes, label: `Ticket A, ${duration(a.outbound.duration_minutes)}` },
        { kind: "wait", minutes: r.s.outbound_layover_minutes, label: `Wait in ${hub}` },
        { kind: "ticket2", minutes: b.outbound.duration_minutes, label: `Ticket B, ${duration(b.outbound.duration_minutes)}` },
      ],
    },
    {
      departs: b.inbound.departs_local,
      arrives: a.inbound.arrives_local,
      from: b.inbound.origin,
      to: a.inbound.destination,
      minutes: minutes(b.inbound.departs_at, a.inbound.arrives_at),
      how: `via ${hub}, ${r.s.return_layover_minutes >= 24 * 60 ? stay(r.s.return_layover_minutes) : duration(r.s.return_layover_minutes)} change`,
      segments: [
        { kind: "ticket2", minutes: b.inbound.duration_minutes, label: `Ticket B, ${duration(b.inbound.duration_minutes)}` },
        { kind: "wait", minutes: r.s.return_layover_minutes, label: `Wait in ${hub}` },
        { kind: "ticket1", minutes: a.inbound.duration_minutes, label: `Ticket A, ${duration(a.inbound.duration_minutes)}` },
      ],
    },
  ];
}

function flightsOf(r: RtRow) {
  return r.kind === "regular"
    ? [r.fare.outbound, r.fare.inbound]
    : [r.s.to_hub.outbound, r.s.hub_to_destination.outbound, r.s.hub_to_destination.inbound, r.s.to_hub.inbound];
}

function rtFacets(r: RtRow): Facets {
  const j = journeys(r);
  const flights = flightsOf(r);
  return {
    price: r.kind === "regular" ? r.fare.price : r.s.total,
    currency: r.kind === "regular" ? r.fare.currency : r.s.currency,
    // Door to door both ways, including any change of tickets.
    minutes: j[0].minutes + j[1].minutes,
    safety: r.kind === "regular" ? 100 : r.s.risk.score,
    departs: j[0].departs,
    arrives: j[0].arrives,
    heads_home: j[1].departs,
    airlines: airlinesOf(flights),
    stop: r.kind === "regular" ? { code: "-", label: "No split" } : { code: r.s.hub.iata, label: r.s.hub.city },
    kind:
      r.kind === "regular"
        ? "Regular round trip"
        : Math.min(r.s.outbound_layover_minutes, r.s.return_layover_minutes) < 4 * 60
          ? "Round-trip split, quick connection"
          : "Round-trip split",
    simulated: flights.some((f) => f.source === "mock"),
  };
}

/** Round-trip splits and the regular round trip in one list, with sorting and filters. */
export function RoundTripSplits({
  splits,
  passengers,
  regular,
  regularLinks = [],
}: {
  splits: RoundTripSplice[];
  passengers: number;
  /** The regular round-trip ticket, listed alongside so Cheapest and Fastest compare everything. */
  regular?: TripFare | null;
  regularLinks?: BookingLink[];
}) {
  const rows = useMemo<RtRow[]>(() => {
    const out: RtRow[] = splits.map((s) => ({ kind: "split", id: s.id, s }));
    if (regular) out.push({ kind: "regular", id: `reg-${regular.id}`, fare: regular });
    return out;
  }, [splits, regular]);
  const sf = useSortFilter(rows, rtFacets);
  const first = splits[0];
  const home = first?.to_hub.outbound.origin ?? "";
  const dest = first?.hub_to_destination.outbound.destination ?? "";
  return (
    <div className="space-y-4">
      <ResultsToolbar
        state={sf}
        times={[
          { field: "departs", title: `Leaves ${home}` },
          { field: "arrives", title: `Arrives in ${dest}` },
          { field: "heads_home", title: `Heads home from ${dest}` },
        ]}
        stopTitle="Hub"
      />
      <div className="space-y-2.5" key={sf.sort}>
        {sf.shown.map((r) =>
          r.kind === "split" ? (
            <OptionRow
              key={r.id}
              airlines={airlinesOf(flightsOf(r))}
              journeys={journeys(r)}
              price={r.s.total}
              currency={r.s.currency}
              simulated={flightsOf(r).some((f) => f.source === "mock")}
              highlight={r.s.id === first?.id}
              priceNote={<span className="font-semibold text-risk-low">Save {money(r.s.savings, r.s.currency)}</span>}
              tags={
                <>
                  {r.s.id === first?.id && <Tag tone="info">Biggest saving</Tag>}
                  <RiskTag risk={r.s.risk} />
                  {Math.min(r.s.outbound_layover_minutes, r.s.return_layover_minutes) < 4 * 60 && (
                    <Tag tone="warn">Quick connection</Tag>
                  )}
                  {r.s.date_changes.length > 0 && (
                    <Tag tone="warn">
                      {r.s.date_changes.length} date change{r.s.date_changes.length > 1 ? "s" : ""}
                    </Tag>
                  )}
                </>
              }
            >
              <RoundTripSplitCard split={r.s} passengers={passengers} />
            </OptionRow>
          ) : (
            <OptionRow
              key={r.id}
              airlines={airlinesOf(flightsOf(r))}
              journeys={journeys(r)}
              price={r.fare.price}
              currency={r.fare.currency}
              simulated={flightsOf(r).some((f) => f.source === "mock")}
              priceNote={<span className="text-muted-foreground">Regular ticket</span>}
              tags={
                <>
                  <Tag>Price to beat</Tag>
                  <Tag tone="good">No self-transfer</Tag>
                </>
              }
            >
              <div className="space-y-4 rounded-2xl border bg-card p-4 sm:p-5">
                <FlightRow flight={r.fare.outbound} label="Out" />
                <FlightRow flight={r.fare.inbound} label="Back" />
                <BookButtons links={regularLinks} />
              </div>
            </OptionRow>
          ),
        )}
      </div>
    </div>
  );
}

function Links({ title, links }: { title: string; links: BookingLink[] }) {
  return (
    <div className="space-y-1.5">
      <p className="text-xs font-semibold text-white/80">{title}</p>
      <div className="flex flex-wrap gap-2">
        {links.map((l) => (
          <a
            key={l.url}
            href={l.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1.5 text-xs font-semibold text-ink hover:bg-brand"
          >
            {l.provider_name} <ExternalLink className="h-3 w-3" aria-hidden />
          </a>
        ))}
      </div>
    </div>
  );
}

function Connection({ minutes, label, city }: { minutes: number; label: string; city: string }) {
  return (
    <div className="flex items-center gap-3">
      <span className="h-px flex-1 border-t border-dashed border-foreground/25" />
      <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-0.5 rounded-2xl bg-muted px-3.5 py-1.5 text-xs">
        <span className="flex items-center gap-1.5 font-semibold">
          <Clock className="h-3.5 w-3.5" aria-hidden />
          {minutes >= 24 * 60 ? stay(minutes) : duration(minutes)} in {city} · {label}
        </span>
        <span className="flex items-center gap-1.5 text-muted-foreground">
          <Luggage className="h-3.5 w-3.5" aria-hidden />
          Collect and re-check bags
        </span>
      </div>
      <span className="h-px flex-1 border-t border-dashed border-foreground/25" />
    </div>
  );
}

export function RoundTripSplitCard({ split: s, best, passengers }: { split: RoundTripSplice; best?: boolean; passengers: number }) {
  const [details, setDetails] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const a = s.to_hub;
  const b = s.hub_to_destination;
  const dest = b.outbound.destination;
  const home = a.outbound.origin;

  return (
    <article
      className={cn(
        "rise overflow-hidden rounded-3xl border bg-card shadow-lift",
        best && "ring-2 ring-brand ring-offset-2 ring-offset-background",
      )}
    >
      <div className="grid lg:grid-cols-[1fr_19rem]">
        <div className="space-y-4 p-5 sm:p-6">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <h3 className="font-display text-xl font-semibold tracking-tight">
              Round trips via {s.hub.city}{" "}
              <span className="font-mono text-sm font-medium text-muted-foreground">{s.hub.iata}</span>
            </h3>
            <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-0.5 text-xs font-semibold">
              <Repeat2 className="h-3 w-3" aria-hidden /> 2 round-trip tickets
            </span>
            <RiskBadge
              level={s.risk.level}
              score={s.risk.score}
              miss={s.risk.miss_chance}
              history={s.risk.history}
              className="sm:ml-auto"
            />
          </div>

          {s.date_changes.length > 0 ? (
            <ul className="space-y-1 rounded-2xl border border-risk-medium/30 bg-risk-medium/5 px-3.5 py-2.5 text-xs">
              {s.date_changes.map((c) => (
                <li key={c} className="flex items-start gap-1.5 font-medium">
                  <CalendarClock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-risk-medium" aria-hidden />
                  {c}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs font-medium text-risk-low">Fits the dates you asked for.</p>
          )}

          <div className="space-y-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">Going out</p>
            <FlightRow flight={a.outbound} label={`Ticket A · ${home}⇄${s.hub.iata}`} />
            <Connection minutes={s.outbound_layover_minutes} label={s.outbound_stop_label} city={s.hub.city} />
            <FlightRow flight={b.outbound} label={`Ticket B · ${s.hub.iata}⇄${dest}`} />
          </div>
          <div className="space-y-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">Coming back</p>
            <FlightRow flight={b.inbound} label={`Ticket B · ${s.hub.iata}⇄${dest}`} />
            <Connection minutes={s.return_layover_minutes} label={s.return_stop_label} city={s.hub.city} />
            <FlightRow flight={a.inbound} label={`Ticket A · ${home}⇄${s.hub.iata}`} />
          </div>

          <div>
            <button
              type="button"
              onClick={() => setDetails((v) => !v)}
              aria-expanded={details}
              className="inline-flex items-center gap-1 text-xs font-semibold text-muted-foreground hover:text-foreground"
            >
              Risk and trip details
              <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", details && "rotate-180")} aria-hidden />
            </button>
            {details && (
              <div className="mt-3 grid gap-3 rounded-2xl bg-muted/60 p-4 text-xs sm:grid-cols-2">
                <div>
                  <div className="mb-1 font-semibold">Why this risk score</div>
                  <ul className="space-y-1 text-muted-foreground">
                    {s.risk.reasons.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                    <li>Minimum time to change tickets here: {duration(s.mct_minutes)}</li>
                  </ul>
                </div>
                <div>
                  <div className="mb-1 font-semibold">Good to know</div>
                  <ul className="space-y-1 text-muted-foreground">
                    {s.notices.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </div>
        </div>

        <aside className="relative flex flex-col gap-4 border-t border-dashed border-white/25 bg-ink p-5 text-white sm:p-6 lg:border-l lg:border-t-0">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-white/60">Whole trip saves</div>
            <div className="flex items-baseline gap-2">
              <span className="font-display text-4xl font-bold tracking-tight text-brand">{money(s.savings, s.currency)}</span>
              <span className="font-mono text-sm text-brand/80">−{s.savings_pct}%</span>
            </div>
          </div>
          <dl className="space-y-1.5 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-white/60">{s.baseline_kind === "round_trip" ? "Regular round trip" : "Two regular one-ways"}</dt>
              <dd className="font-mono tabular-nums text-white/60 line-through">{money(s.baseline, s.currency)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-white/60">Ticket A, {home}⇄{s.hub.iata}</dt>
              <dd className="font-mono tabular-nums text-white/80">{money(a.price, a.currency)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-white/60">Ticket B, {s.hub.iata}⇄{dest}</dt>
              <dd className="font-mono tabular-nums text-white/80">{money(b.price, b.currency)}</dd>
            </div>
            <div className="flex items-baseline justify-between gap-3 border-t border-white/15 pt-2">
              <dt className="font-semibold">
                You pay{passengers > 1 ? <span className="font-normal text-white/60"> · {passengers} travellers</span> : null}
              </dt>
              <dd className="font-mono text-xl font-semibold tabular-nums">{money(s.total, s.currency)}</dd>
            </div>
          </dl>
          <div className="mt-auto space-y-3">
            <RiskConsent id={`consent-${s.id}`} checked={agreed} onChange={setAgreed} dark />
            {agreed ? (
              <div className="space-y-3">
                <Links title={`Book ticket A first: ${home} ⇄ ${s.hub.iata} round trip`} links={s.to_hub_links} />
                <Links title={`Then ticket B: ${s.hub.iata} ⇄ ${dest} round trip`} links={s.hub_to_destination_links} />
                <p className="text-[11px] text-white/50">
                  Prices change: book ticket A, then check ticket B still fits before buying it.
                </p>
              </div>
            ) : (
              <p className="text-center text-[11px] text-white/50">Tick the box to see booking links.</p>
            )}
          </div>
        </aside>
      </div>
    </article>
  );
}
