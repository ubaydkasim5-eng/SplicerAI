import { Plane } from "lucide-react";
import { AirlineLogos, carrierLabel } from "@/components/airline-logo";
import { cn, duration, localTime } from "@/lib/utils";
import type { FlightOffer } from "@/lib/types";

export function FlightRow({ flight, label, muted }: { flight: FlightOffer; label?: string; muted?: boolean }) {
  const dep = localTime(flight.departs_local);
  const arr = localTime(flight.arrives_local);
  return (
    <div>
      <div className="mb-2 flex min-w-0 items-center gap-2.5">
        <AirlineLogos flight={flight} />
        <div className="min-w-0 leading-tight">
          <div className="truncate text-sm font-semibold">{carrierLabel(flight)}</div>
          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            {label && (
              <span className="rounded bg-ink px-1.5 py-px font-mono text-[10px] font-semibold uppercase tracking-wide text-lime">
                {label}
              </span>
            )}
            <span className="font-mono">{flight.flight_number}</span>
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
    </div>
  );
}
