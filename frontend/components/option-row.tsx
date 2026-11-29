"use client";

import { useState } from "react";
import { ChevronDown, Plane } from "lucide-react";
import { AirlineLogo } from "@/components/airline-logo";
import { carriersOf } from "@/lib/carriers";
import { cn, duration, money } from "@/lib/utils";
import type { Carrier, FlightOffer } from "@/lib/types";
import { airAndGround, type Step } from "@/lib/timeline";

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

/** Where the trip starts, stops or ends: a dot on the line with the airport code under it. */
function Node({ code, edge }: { code: string; edge?: "start" | "end" }) {
  return (
    <span className={cn("flex shrink-0 flex-col items-center", edge === "start" && "items-start", edge === "end" && "items-end")}>
      <span className="flex h-3 items-center">
        <span className="h-2 w-2 rounded-full border-2 border-foreground/70 bg-card" />
      </span>
      <span className="mt-1 font-mono text-[11px] font-semibold text-foreground">{code}</span>
    </span>
  );
}

/**
 * The whole trip as a line, sized by time: every flight with its length, every wait with its
 * length and what happens there (a normal layover, or changing tickets). Nothing hidden.
 */
export function JourneyTimeline({ steps }: { steps: Step[] }) {
  const first = steps.find((s) => s.kind === "flight");
  const last = [...steps].reverse().find((s) => s.kind === "flight");
  if (!first || first.kind !== "flight" || !last || last.kind !== "flight") return null;

  const parts: React.ReactNode[] = [<Node key="start" code={first.from} edge="start" />];
  steps.forEach((s, i) => {
    // Longer pieces get more room, but never less than their label: nothing overlaps.
    const grow = { flexGrow: Math.sqrt(Math.max(s.minutes, 30)), flexBasis: 0 };
    if (s.kind === "flight") {
      const prev = steps[i - 1];
      if (i > 0 && prev?.kind === "flight") parts.push(<Node key={`n${i}`} code={s.from} />);
      parts.push(
        <span key={i} style={grow} className="flex min-w-max flex-col items-stretch px-1">
          <span className="flex h-3 items-center">
            <span
              className={cn(
                "h-1 w-full rounded-full",
                s.ticket === "t1" ? "bg-indigo" : s.ticket === "t2" ? "bg-brand" : "bg-foreground/35",
              )}
            />
          </span>
          <span className="mt-1 whitespace-nowrap text-center text-[11px] tabular-nums text-muted-foreground">
            {duration(s.minutes)}
            {s.hiddenStops > 0 && ` · ${s.hiddenStops} stop${s.hiddenStops > 1 ? "s" : ""}`}
          </span>
        </span>,
      );
    } else {
      parts.push(
        <span
          key={i}
          style={grow}
          title={s.selfTransfer ? `Change tickets in ${s.at}: collect bags, check in again` : `Layover in ${s.at}`}
          className="flex min-w-max flex-col items-center"
        >
          <span className="flex h-3 w-full items-center gap-1">
            <span className="h-2 w-2 shrink-0 rounded-full border-2 border-foreground/70 bg-card" />
            <span
              className={cn(
                "h-0 flex-1 border-t-2",
                s.selfTransfer ? "border-dotted border-cta" : "border-dotted border-muted-foreground/50",
              )}
            />
            <span className="h-2 w-2 shrink-0 rounded-full border-2 border-foreground/70 bg-card" />
          </span>
          <span
            className={cn(
              "mt-0.5 rounded-md px-1.5 py-0.5 text-center text-[11px] leading-[14px]",
              s.selfTransfer ? "bg-cta/10 font-semibold text-cta" : "bg-muted text-muted-foreground",
            )}
          >
            <span className="block whitespace-nowrap">
              <span className="font-mono font-semibold">{s.at}</span> · {duration(s.minutes)}
            </span>
            <span className="block whitespace-nowrap font-normal">{s.selfTransfer ? "change tickets" : "layover"}</span>
          </span>
        </span>,
      );
    }
  });
  parts.push(<Node key="end" code={last.to} edge="end" />);

  return (
    <span className="flex w-full items-start" aria-label={describe(steps)}>
      {parts}
    </span>
  );
}

/** The timeline in one sentence, for screen readers. */
function describe(steps: Step[]) {
  return steps
    .map((s) =>
      s.kind === "flight"
        ? `Flight ${s.from} to ${s.to}, ${duration(s.minutes)}`
        : `${s.selfTransfer ? "Change tickets" : "Layover"} in ${s.at}, ${duration(s.minutes)}`,
    )
    .join("; ");
}

function hhmm(iso: string) {
  return iso.slice(11, 16);
}

function dayDiff(a: string, b: string) {
  const d = (Date.parse(b.slice(0, 10)) - Date.parse(a.slice(0, 10))) / 864e5;
  return Math.round(d);
}

/** Flying and layover time for one journey; without step detail, the door-to-door total stands in. */
function timeSplit(j: Journey): { flying: number; ground: number } | null {
  if (!j.steps || j.steps.length === 0) return null;
  return airAndGround(j.steps);
}

/** "19h 40m flying + 19h 35m layovers", or the door-to-door total when the split is unknown. */
function timeText(j: Journey) {
  const t = timeSplit(j);
  if (!t) return `${duration(j.minutes)} total`;
  return t.ground > 0 ? `${duration(t.flying)} flying + ${duration(t.ground)} layovers` : `${duration(t.flying)} flying`;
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
    <div className="grid grid-cols-1 items-baseline gap-x-4 sm:grid-cols-[11rem_1fr]">
      <div className="whitespace-nowrap font-mono text-base font-semibold tabular-nums sm:text-lg">
        {hhmm(j.departs)} – {hhmm(j.arrives)}
        {plus > 0 && <sup className="ml-0.5 text-[10px] font-semibold text-risk-medium">+{plus}</sup>}
      </div>
      <div className="truncate text-xs text-muted-foreground">
        <span className="font-mono font-semibold text-foreground">
          {j.from}–{j.to}
        </span>{" "}
        · {j.how}
      </div>
      {/* Phones have no time column on the right: flying and layover time get their own line. */}
      <div className="text-xs font-semibold text-foreground sm:hidden">{timeText(j)}</div>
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
        </span>
        <span className="flex items-center gap-3 self-start sm:gap-5">
          <span className="hidden text-right text-sm tabular-nums text-muted-foreground sm:block">
            {journeys.map((j, i) => {
              const t = timeSplit(j);
              // Two short lines per journey, the same height as its line of times on the left.
              return t ? (
                <span key={i} className="flex h-7 flex-col justify-center whitespace-nowrap">
                  <span className="text-[13px] leading-[14px]">
                    <span className="font-semibold text-foreground">{duration(t.flying)}</span> flying
                  </span>
                  <span className="text-[11px] leading-[13px]">
                    {t.ground > 0 ? `+ ${duration(t.ground)} layovers` : "no layovers"}
                  </span>
                </span>
              ) : (
                <span key={i} className="block leading-7">
                  {duration(journeys.length > 1 ? j.minutes : total)}
                  {journeys.length === 1 && <span className="ml-1 text-[11px]">total</span>}
                </span>
              );
            })}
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
        {/* Full width under the times, so the timeline has room even on a phone. */}
        <span className="col-span-3 min-w-0 space-y-2.5 sm:col-span-2 sm:col-start-2">
          {journeys.map((j, i) =>
            j.steps && j.steps.length > 0 ? <JourneyTimeline key={i} steps={j.steps} /> : null,
          )}
          {tags && <span className="flex flex-wrap items-center gap-1.5">{tags}</span>}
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
