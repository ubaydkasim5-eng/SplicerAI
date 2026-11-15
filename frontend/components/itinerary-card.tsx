import { Clock, Luggage } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { CheckoutPanel } from "@/components/checkout-panel";
import { FlightRow } from "@/components/flight-row";
import { RiskBadge } from "@/components/risk-badge";
import { duration, money } from "@/lib/utils";
import type { FlightOffer, Itinerary } from "@/lib/types";

export function DirectCard({ flight }: { flight: FlightOffer }) {
  return (
    <Card className="p-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
        <div className="flex-1 space-y-3">
          <div className="flex items-center gap-2">
            <Badge variant="secondary">{flight.stops === 0 ? "Direct" : "Single ticket"}</Badge>
            <span className="text-xs text-muted-foreground">The fare to beat</span>
          </div>
          <FlightRow flight={flight} />
        </div>
        <div className="sm:w-44 sm:border-l sm:pl-5 sm:text-right">
          <div className="text-2xl font-bold tabular-nums">{money(flight.price, flight.currency)}</div>
          <div className="text-xs text-muted-foreground">
            {flight.stops === 0 ? "one ticket, nonstop" : "one ticket, airline-protected connection"}
          </div>
        </div>
      </div>
    </Card>
  );
}

export function ItineraryCard({
  itinerary: it,
  passengers,
  sandbox,
}: {
  itinerary: Itinerary;
  passengers: number;
  sandbox: boolean;
}) {
  const [leg1, leg2] = it.legs;
  return (
    <Card className="p-5">
      <div className="flex flex-col gap-5 lg:flex-row">
        <div className="flex-1 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge>Splicer self-transfer</Badge>
            <span className="text-sm font-medium">
              via {it.waypoint.city} ({it.waypoint.iata})
            </span>
            <RiskBadge level={it.risk.level} score={it.risk.score} />
          </div>

          <FlightRow flight={leg1} label="Ticket 1" />

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <Clock className="h-3.5 w-3.5" aria-hidden />
              {duration(it.layover_minutes)} in {it.waypoint.city}
              <span className="opacity-70">(minimum {duration(it.mct_minutes)})</span>
            </span>
            <span className="flex items-center gap-1.5">
              <Luggage className="h-3.5 w-3.5" aria-hidden />
              Collect and re-check bags
            </span>
          </div>

          <FlightRow flight={leg2} label="Ticket 2" />

          <ul className="space-y-0.5 text-xs text-muted-foreground">
            {it.risk.reasons.map((r) => (
              <li key={r}>• {r}</li>
            ))}
            <li>• Total journey {duration(it.total_duration_minutes)}</li>
          </ul>
        </div>

        <div className="flex flex-col gap-3 lg:w-64 lg:border-l lg:pl-5">
          <div>
            <Badge variant="savings" className="text-sm">
              Save {money(it.net_savings, it.currency)} · {it.savings_pct}%
            </Badge>
            <div className="mt-2 flex items-baseline gap-2">
              <span className="text-2xl font-bold tabular-nums">{money(it.spliced_price, it.currency)}</span>
              <span className="text-sm text-muted-foreground line-through">
                {money(it.direct_price, it.currency)}
              </span>
            </div>
            <div className="text-xs text-muted-foreground">
              {money(leg1.price, it.currency)} + {money(leg2.price, it.currency)}
              {passengers > 1 ? ` for ${passengers} travellers` : ""}
            </div>
          </div>
          <CheckoutPanel itinerary={it} passengers={passengers} sandbox={sandbox} />
        </div>
      </div>
    </Card>
  );
}
