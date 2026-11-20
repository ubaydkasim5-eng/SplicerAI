"use client";

import { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { carrierLabel } from "@/lib/carriers";
import { duration, money } from "@/lib/utils";
import type { Airport, QuickFares } from "@/lib/types";

/** What the engine is doing, in order, with roughly when each step starts (seconds). */
const STEPS = [
  { at: 0, text: "Shortlisting airports along your route" },
  { at: 1, text: "Finding the regular fare and first tickets, together" },
  { at: 10, text: "Pricing onward tickets and pairing them up" },
  { at: 20, text: "Checking connection times and delay history" },
  { at: 26, text: "Ranking the best splices" },
];

const RT_STEP = { at: 6, text: "Trying round-trip tickets through hubs" };

/**
 * Shown the moment someone searches, until results stream in: so it's always clear
 * Splicer is working, what it's doing, and roughly how long it takes.
 */
export function Searching({
  origin,
  destination,
  roundTrip,
  startedAt,
  regular,
}: {
  origin: Airport | null;
  destination: Airport | null;
  roundTrip: boolean;
  /** When the search began (ms since epoch), so the timer carries on across stages. */
  startedAt: number;
  /** The regular fares, once found: shown while splits are still being priced. */
  regular?: QuickFares | null;
}) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const tick = () => setSecs(Math.max(0, Math.floor((Date.now() - startedAt) / 1000)));
    tick();
    const t = setInterval(tick, 500);
    return () => clearInterval(t);
  }, [startedAt]);

  const steps = roundTrip ? [...STEPS.slice(0, 4), RT_STEP, ...STEPS.slice(4)].sort((a, b) => a.at - b.at) : STEPS;
  // Once the regular fare is in, the first two steps are done whatever the clock says.
  const current = Math.max(steps.filter((s) => secs >= s.at).length - 1, regular ? 2 : 0);
  const from = origin?.iata ?? "";
  const to = destination?.iata ?? "";

  return (
    <section
      role="status"
      aria-live="polite"
      className="theme-dark hero-bg overflow-hidden rounded-3xl border p-6 text-white shadow-float sm:p-8"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-2xl font-bold tracking-tight sm:text-3xl">
          Searching for splices{origin && destination ? ` ${origin.city} → ${destination.city}` : ""}
        </h2>
        <span className="font-mono text-sm tabular-nums text-white/60">{secs}s</span>
      </div>
      <p className="mt-1 text-sm text-white/60">
        We price hundreds of ticket pairs live, so this usually takes {roundTrip ? "20–45" : "10–30"} seconds.
      </p>

      {regular && (regular.outbound || regular.round_trip) && (
        <div className="mt-4 rounded-2xl border border-white/10 bg-white/5 p-4">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-brand">Regular fare found</p>
          <div className="mt-1.5 space-y-1 text-sm">
            {regular.round_trip ? (
              <p>
                <span className="font-mono text-lg font-semibold">
                  {money(regular.round_trip.price, regular.round_trip.currency)}
                </span>{" "}
                <span className="text-white/60">
                  regular round trip · {carrierLabel(regular.round_trip.outbound)}
                </span>
              </p>
            ) : null}
            {!regular.round_trip && regular.outbound && (
              <p>
                <span className="font-mono text-lg font-semibold">{money(regular.outbound.price, regular.outbound.currency)}</span>{" "}
                <span className="text-white/60">
                  {carrierLabel(regular.outbound)} · {duration(regular.outbound.duration_minutes)} ·{" "}
                  {regular.outbound.stops === 0 ? "nonstop" : `${regular.outbound.stops} stop${regular.outbound.stops > 1 ? "s" : ""}`}
                </span>
              </p>
            )}
          </div>
          <p className="mt-1.5 text-xs text-white/60">That&apos;s the price to beat. Now looking for cheaper splits…</p>
        </div>
      )}

      {/* A plane flying the route, looping while we search. */}
      <svg viewBox="0 0 600 120" className="mt-4 w-full" aria-hidden>
        <path id="search-arc" d="M30 100 Q300 -30 570 100" fill="none" stroke="white" strokeOpacity="0.15" strokeWidth="2" />
        <path
          d="M30 100 Q300 -30 570 100"
          fill="none"
          stroke="hsl(var(--brand))"
          strokeWidth="2"
          strokeLinecap="round"
          className="dash-fly"
        />
        {[0.3, 0.5, 0.7].map((t) => {
          const u = 1 - t;
          const x = u * u * 30 + 2 * u * t * 300 + t * t * 570;
          const y = u * u * 100 + 2 * u * t * -30 + t * t * 100;
          return (
            <circle key={t} cx={x} cy={y} r="4" fill="hsl(var(--indigo))" className="animate-pulse" style={{ animationDelay: `${t}s` }} />
          );
        })}
        <circle cx="30" cy="100" r="6" fill="white" />
        <circle cx="570" cy="100" r="6" fill="white" />
        <text x="30" y="118" fill="white" fillOpacity="0.6" fontSize="12" textAnchor="middle" style={{ fontFamily: "var(--font-mono)" }}>
          {from}
        </text>
        <text x="570" y="118" fill="white" fillOpacity="0.6" fontSize="12" textAnchor="middle" style={{ fontFamily: "var(--font-mono)" }}>
          {to}
        </text>
        <g className="motion-safe:block">
          <path d="M-9 0 L9 0 M0 0 L-5 -7 M0 0 L-5 7 M-8 0 L-11 -4 M-8 0 L-11 4" stroke="hsl(var(--brand))" strokeWidth="2.5" strokeLinecap="round" />
          <animateMotion dur="3.2s" repeatCount="indefinite" rotate="auto" path="M30 100 Q300 -30 570 100" />
        </g>
      </svg>

      <ol className="mt-4 grid gap-2 sm:grid-cols-2">
        {steps.map((s, i) => {
          const done = i < current;
          const now = i === current;
          return (
            <li
              key={s.text}
              className={cn(
                "flex items-center gap-2 text-sm transition-opacity",
                done ? "text-white/60" : now ? "font-semibold text-white" : "text-white/30",
              )}
            >
              {done ? (
                <Check className="h-4 w-4 shrink-0 text-brand" aria-hidden />
              ) : now ? (
                <Loader2 className="h-4 w-4 shrink-0 animate-spin text-brand" aria-hidden />
              ) : (
                <span className="h-4 w-4 shrink-0 rounded-full border border-white/20" aria-hidden />
              )}
              {s.text}
            </li>
          );
        })}
      </ol>

      <div className="mt-5 h-1 overflow-hidden rounded-full bg-white/10">
        <div
          className="h-full rounded-full bg-brand transition-[width] duration-500"
          style={{ width: `${Math.min(95, (secs / (roundTrip ? 40 : 28)) * 100)}%` }}
        />
      </div>
    </section>
  );
}
