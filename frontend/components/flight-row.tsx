import { Plane } from "lucide-react";
import { duration, localTime } from "@/lib/utils";
import type { FlightOffer } from "@/lib/types";

export function FlightRow({ flight, label }: { flight: FlightOffer; label?: string }) {
  const dep = localTime(flight.departs_local);
  const arr = localTime(flight.arrives_local);
  return (
    <div className="grid grid-cols-[6rem_1fr_6rem] items-center gap-3">
      <div>
        <div className="text-lg font-semibold tabular-nums">{dep.time}</div>
        <div className="whitespace-nowrap text-xs text-muted-foreground">
          {flight.origin} · {dep.date}
        </div>
      </div>
      <div className="min-w-0 text-center">
        <div className="flex items-center gap-2 text-muted-foreground">
          <span className="h-px flex-1 bg-border" />
          <Plane className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span className="h-px flex-1 bg-border" />
        </div>
        <div className="mt-1 truncate text-xs text-muted-foreground">
          {label ? `${label} · ` : ""}
          {flight.carrier_name} {flight.flight_number} · {duration(flight.duration_minutes)}
          {flight.stops > 0 ? ` · ${flight.stops} stop` : ""}
        </div>
      </div>
      <div className="text-right">
        <div className="text-lg font-semibold tabular-nums">{arr.time}</div>
        <div className="whitespace-nowrap text-xs text-muted-foreground">
          {flight.destination} · {arr.date}
        </div>
      </div>
    </div>
  );
}
