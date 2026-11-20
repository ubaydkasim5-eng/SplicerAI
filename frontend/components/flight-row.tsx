import { AlertTriangle, Luggage, Plane } from "lucide-react";
import { AirlineLogos } from "@/components/airline-logo";
import { carrierLabel } from "@/lib/carriers";
import { cn, duration, localTime } from "@/lib/utils";
import type { FlightOffer } from "@/lib/types";

const BAG_TEXT: Record<string, string> = {
  reported_included: "Bag included",
  estimated: "Bag fee in price (est.)",
  unknown: "Bag fee not in price",
};

function BagNote({ flight }: { flight: FlightOffer }) {
  let text: string | null = null;
  if (flight.bag_pricing) text = BAG_TEXT[flight.bag_pricing] ?? null;
  else if (flight.checked_bags != null) text = flight.checked_bags > 0 ? `${flight.checked_bags} bag included` : "No checked bag";
  if (!text) return null;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-0.5",
        flight.bag_pricing === "unknown" && "font-medium text-risk-medium",
      )}
    >
      <Luggage className="h-3 w-3" aria-hidden /> {text}
    </span>
  );
}

const mins = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60000);

/** A ticket with stops, flight by flight: each flight, each layover, and the total. */
function SegmentList({ flight }: { flight: FlightOffer }) {
  const segs = flight.segments ?? [];
  if (segs.length < 2) return null;
  return (
    <ol className="mt-3 space-y-1 rounded-xl bg-muted/60 p-3 text-xs">
      {segs.map((s, i) => {
        const d = localTime(s.departs_local);
        const a = localTime(s.arrives_local);
        const wait = i > 0 ? mins(segs[i - 1].arrives_at, s.departs_at) : 0;
        return (
          <li key={i} className="space-y-1">
            {i > 0 && (
              <div className="flex items-center gap-2 pl-5 text-muted-foreground">
                <span className="h-3 border-l border-dashed border-muted-foreground/60" aria-hidden />
                Layover in <span className="font-mono font-semibold text-foreground">{s.origin}</span>
                <span className="ml-auto tabular-nums font-semibold text-foreground">{duration(wait)}</span>
              </div>
            )}
            <div className="flex items-center gap-2">
              <Plane className="h-3.5 w-3.5 shrink-0 rotate-45 text-muted-foreground" aria-hidden />
              <span className="font-mono font-semibold">
                {s.origin} {d.time} → {s.destination} {a.time}
              </span>
              <span className="text-muted-foreground">
                {a.date !== d.date ? `${d.date} → ${a.date}` : d.date} · {s.flight_number}
              </span>
              <span className="ml-auto tabular-nums font-semibold">{duration(s.duration_minutes)}</span>
            </div>
          </li>
        );
      })}
      <li className="flex items-center gap-2 border-t pt-1.5 font-semibold">
        Total on this ticket
        <span className="ml-auto tabular-nums">{duration(flight.duration_minutes)}</span>
      </li>
    </ol>
  );
}

export function FlightRow({ flight, label, muted }: { flight: FlightOffer; label?: string; muted?: boolean }) {
  const dep = localTime(flight.departs_local);
  const arr = localTime(flight.arrives_local);
  return (
    <div>
      <div className="mb-2 flex min-w-0 items-center gap-2.5">
        <AirlineLogos flight={flight} />
        <div className="min-w-0 leading-tight">
          <div className="truncate text-sm font-semibold">{carrierLabel(flight)}</div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
            {label && (
              <span className="rounded bg-ink px-1.5 py-px font-mono text-[10px] font-semibold uppercase tracking-wide text-brand">
                {label}
              </span>
            )}
            <span className="font-mono">{flight.flight_number}</span>
            <BagNote flight={flight} />
            {flight.price_verified === false && (
              <span
                className="inline-flex items-center gap-0.5 font-medium text-risk-medium"
                title="The price source couldn't confirm this fare. Check it on the booking site."
              >
                <AlertTriangle className="h-3 w-3" aria-hidden /> Price unconfirmed
              </span>
            )}
          </div>
        </div>
      </div>
      <div className="grid grid-cols-[auto_1fr_auto] items-center gap-3 sm:gap-4">
        <div>
          <div className={cn("font-mono text-xl font-semibold tabular-nums sm:text-2xl", muted && "text-foreground/80")}>
            {dep.time}
          </div>
          <div className="whitespace-nowrap text-xs text-muted-foreground">
            <span className="font-mono font-semibold text-foreground">{flight.origin}</span> · {dep.date}
          </div>
        </div>
        <div className="min-w-0 text-center">
          <div className="text-[11px] font-medium text-muted-foreground">
            {duration(flight.duration_minutes)}
            {flight.stops > 0
              ? ` · ${flight.stops} stop${flight.stops > 1 ? "s" : ""}${flight.via?.length ? ` via ${flight.via.join(", ")}` : ""}`
              : " · nonstop"}
          </div>
          <div className="flex items-center gap-1.5 text-muted-foreground">
            <span className="h-1.5 w-1.5 rounded-full border border-current" />
            <span className="h-px flex-1 bg-current opacity-40" />
            <Plane className="h-3.5 w-3.5 shrink-0 rotate-45" aria-hidden />
            <span className="h-px flex-1 bg-current opacity-40" />
            <span className="h-1.5 w-1.5 rounded-full bg-current" />
          </div>
        </div>
        <div className="text-right">
          <div className={cn("font-mono text-xl font-semibold tabular-nums sm:text-2xl", muted && "text-foreground/80")}>
            {arr.time}
          </div>
          <div className="whitespace-nowrap text-xs text-muted-foreground">
            <span className="font-mono font-semibold text-foreground">{flight.destination}</span> · {arr.date}
          </div>
        </div>
      </div>
      <SegmentList flight={flight} />
    </div>
  );
}
