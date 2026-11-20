"use client";

import { useState } from "react";
import { ChevronDown, Plane } from "lucide-react";
import { AirlineLogo } from "@/components/airline-logo";
import { carriersOf } from "@/lib/carriers";
import { cn, duration, money } from "@/lib/utils";
import type { Carrier, FlightOffer } from "@/lib/types";
import type { Step } from "@/lib/timeline";

export interface Journey {
  /** Airport-local ISO times. */
  departs: string;
  arrives: string;
  from: string;
  to: string;
  minutes: number;
  /** "Nonstop", "1 stop · DEN", "Split in San Francisco · 5h 38m change". */
  how: string;
  /** Every flight and wait, for the journey bar and the breakdown. */
  steps?: Step[];
}

/** Splicer's signature: the whole trip as a bar, sized by time. Every flight and every wait. */
export function JourneyBar({ steps }: { steps: Step[] }) {
  return (
    <span className="flex h-2 items-center gap-[3px]" aria-hidden>
      {steps.map((s, i) => (
        <span
          key={i}
          title={s.kind === "flight" ? `${s.from}→${s.to}, ${duration(s.minutes)}` : `Wait in ${s.at}, ${duration(s.minutes)}`}
          style={{ flexGrow: Math.max(s.minutes, 25), flexBasis: 0 }}
          className={cn(
            s.kind === "flight" && "h-1.5 rounded-full",
            s.kind === "flight" && s.ticket === "t1" && "bg-indigo",
            s.kind === "flight" && s.ticket === "t2" && "bg-brand",
            s.kind === "flight" && s.ticket === "one" && "bg-muted-foreground/60",
            s.kind === "wait" && s.selfTransfer && "h-0 border-t-2 border-dotted border-brand",
            s.kind === "wait" && !s.selfTransfer && "h-0 border-t border-dashed border-muted-foreground/60",
          )}
        />
      ))}
    </span>
  );
}

/** Every flight and wait in words, summed up at the end: nothing hidden. */
export function StepsBreakdown({ steps, total }: { steps: Step[]; total: number }) {
  return (
    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11px] leading-5 text-muted-foreground">
      {steps.map((s, i) => (
        <span key={i} className="inline-flex items-center gap-1.5">
          {i > 0 && <span aria-hidden>·</span>}
          {s.kind === "flight" ? (
            <span className="inline-flex items-center gap-1">
              <Plane
                className={cn(
                  "h-3 w-3 rotate-45",
                  s.ticket === "t1" ? "text-indigo" : s.ticket === "t2" ? "text-brand" : "text-foreground/60",
                )}
                aria-hidden
              />
              <span className="font-mono text-foreground">
                {s.from}–{s.to}
              </span>
              {duration(s.minutes)}
              {s.hiddenStops > 0 && ` (${s.hiddenStops} stop${s.hiddenStops > 1 ? "s" : ""} inside)`}
            </span>
          ) : (
            <span
              className={cn(
                "rounded px-1",
                s.selfTransfer ? "bg-brand/15 font-semibold text-foreground" : "bg-muted text-foreground/80",
              )}
            >
              {s.selfTransfer ? "change tickets" : "layover"} in {s.at} {duration(s.minutes)}
            </span>
          )}
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5">
        <span aria-hidden>=</span>
        <span className="font-semibold text-foreground">{duration(total)} total</span>
      </span>
    </span>
  );
}

function hhmm(iso: string) {
  return iso.slice(11, 16);
}

function dayDiff(a: string, b: string) {
  const d = (Date.parse(b.slice(0, 10)) - Date.parse(a.slice(0, 10))) / 864e5;
  return Math.round(d);
}

/** Airlines across a set of tickets, in order, once each. */
export function airlinesOf(flights: FlightOffer[]): Carrier[] {
  const out: Carrier[] = [];
  for (const f of flights) for (const c of carriersOf(f)) if (!out.some((x) => x.code === c.code)) out.push(c);
  return out;
}

function JourneyLine({ j }: { j: Journey }) {
  const plus = dayDiff(j.departs, j.arrives);
  return (
    <div className="grid grid-cols-[1fr_auto] items-baseline gap-x-4 sm:grid-cols-[11rem_1fr]">
      <div className="font-mono text-base font-semibold tabular-nums sm:text-lg">
        {hhmm(j.departs)} – {hhmm(j.arrives)}
        {plus > 0 && <sup className="ml-0.5 text-[10px] font-semibold text-risk-medium">+{plus}</sup>}
      </div>
      <div className="order-3 col-span-2 truncate text-xs text-muted-foreground sm:order-none sm:col-span-1">
        <span className="font-mono font-semibold text-foreground">
          {j.from}–{j.to}
        </span>{" "}
        · {j.how}
      </div>
      <div className="text-right text-sm tabular-nums text-muted-foreground sm:hidden">{duration(j.minutes)}</div>
      {j.steps && j.steps.length > 0 && (
        <div className="order-4 col-span-2 space-y-1 pt-0.5 sm:col-span-2">
          <JourneyBar steps={j.steps} />
          <StepsBreakdown steps={j.steps} total={j.minutes} />
        </div>
      )}
    </div>
  );
}

/**
 * One result, the way flight sites show it: airline, times, duration, stops and
 * price on a single line, with everything else one click away.
 */
export function OptionRow({
  airlines,
  journeys,
  price,
  currency,
  priceNote,
  tags,
  highlight,
  simulated,
  children,
}: {
  airlines: Carrier[];
  journeys: Journey[];
  price: number;
  currency: string;
  /** Under the price: "Save $120", "Regular ticket"... */
  priceNote?: React.ReactNode;
  /** Small chips under the times: grade, type. */
  tags?: React.ReactNode;
  highlight?: boolean;
  simulated?: boolean;
  /** The full details, shown when the row is opened. */
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const total = journeys.reduce((n, j) => n + j.minutes, 0);
  return (
    <article
      className={cn(
        "overflow-hidden rounded-2xl border bg-card transition-shadow hover:shadow-lift",
        highlight && "border-cta/50 ring-1 ring-cta/30",
        open && "shadow-lift",
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="grid w-full grid-cols-[auto_1fr_auto] items-center gap-3 px-4 py-3.5 text-left sm:gap-5 sm:px-5"
      >
        <span className="flex -space-x-2 self-start pt-0.5">
          {airlines.slice(0, 3).map((c) => (
            <AirlineLogo key={c.code} carrier={c} simulated={simulated} size={30} className="ring-2 ring-card" />
          ))}
        </span>
        <span className="min-w-0 space-y-1.5">
          <span className="block truncate text-xs font-medium text-muted-foreground">
            {airlines.map((a) => a.name).join(" + ")}
          </span>
          {journeys.map((j, i) => (
            <JourneyLine key={i} j={j} />
          ))}
          {tags && <span className="flex flex-wrap items-center gap-1.5 pt-0.5">{tags}</span>}
        </span>
        <span className="flex items-center gap-3 self-start sm:gap-5">
          <span className="hidden text-right text-sm tabular-nums text-muted-foreground sm:block">
            {journeys.length > 1 ? (
              journeys.map((j, i) => (
                <span key={i} className="block leading-7">
                  {duration(j.minutes)}
                </span>
              ))
            ) : (
              <span className="block leading-7">{duration(total)}</span>
            )}
          </span>
          <span className="text-right">
            <span className="block font-mono text-xl font-bold tabular-nums">{money(price, currency)}</span>
            {priceNote && <span className="block text-xs">{priceNote}</span>}
          </span>
          <ChevronDown
            className={cn("mt-1.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")}
            aria-hidden
          />
        </span>
      </button>
      {open && <div className="border-t bg-muted/30 p-3 sm:p-4">{children}</div>}
    </article>
  );
}

export function Tag({ children, tone = "muted" }: { children: React.ReactNode; tone?: "muted" | "good" | "warn" | "bad" | "info" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-px text-[11px] font-semibold",
        tone === "muted" && "bg-muted text-muted-foreground",
        tone === "good" && "bg-risk-low/10 text-risk-low",
        tone === "warn" && "bg-risk-medium/10 text-risk-medium",
        tone === "bad" && "bg-risk-high/10 text-risk-high",
        tone === "info" && "bg-cta/10 text-cta",
      )}
    >
      {children}
    </span>
  );
}
