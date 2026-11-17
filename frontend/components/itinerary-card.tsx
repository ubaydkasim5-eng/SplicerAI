import { Clock, Info, Luggage, MoonStar } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { CheckoutPanel } from "@/components/checkout-panel";
import { FlightRow } from "@/components/flight-row";
import { RiskBadge } from "@/components/risk-badge";
import { UnlockPanel } from "@/components/unlock-panel";
import { duration, money, stay } from "@/lib/utils";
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
  searchId,
}: {
  itinerary: Itinerary;
  passengers: number;
  sandbox: boolean;
  searchId?: string | null;
}) {
  const visaTone =
    it.visa?.status === "ok"
      ? "text-emerald-700"
      : it.visa?.status === "blocked"
        ? "text-destructive"
        : "text-amber-700";
  const [leg1, leg2] = it.legs;
  const stopover = it.stop_nights >= 1;
  return (
    <Card className="p-5">
      <div className="flex flex-col gap-5 lg:flex-row">
        <div className="flex-1 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge>Splicer self-transfer</Badge>
            <Badge variant="outline">{it.stop_label}</Badge>
            <span className="text-sm font-medium">
              via {it.waypoint.city} ({it.waypoint.iata})
            </span>
            <RiskBadge level={it.risk.level} score={it.risk.score} />
          </div>

          <FlightRow flight={leg1} label="Ticket 1" />

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              {stopover ? (
                <MoonStar className="h-3.5 w-3.5" aria-hidden />
              ) : (
                <Clock className="h-3.5 w-3.5" aria-hidden />
              )}
              {stopover ? `${stay(it.layover_minutes)} to explore ${it.waypoint.city}` : `${duration(it.layover_minutes)} in ${it.waypoint.city}`}
              {!stopover && <span className="opacity-70">(minimum {duration(it.mct_minutes)})</span>}
            </span>
            <span className="flex items-center gap-1.5">
              <Luggage className="h-3.5 w-3.5" aria-hidden />
              {stopover ? "Collect bags; lodging not included" : "Collect and re-check bags"}
            </span>
          </div>

          <FlightRow flight={leg2} label="Ticket 2" />

          <ul className="space-y-0.5 text-xs text-muted-foreground">
            {it.risk.reasons.map((r) => (
              <li key={r}>• {r}</li>
            ))}
            <li>• Total journey {duration(it.total_duration_minutes)}</li>
          </ul>

          {(it.visa || it.notices.length > 0) && (
            <ul className="space-y-0.5 rounded-md border px-3 py-2 text-xs">
              {it.visa && (
                <li className={visaTone}>
                  <Info className="mr-1 inline h-3.5 w-3.5" aria-hidden />
                  Entry at {it.waypoint.city}: {it.visa.note}
                </li>
              )}
              {it.notices.map((n) => (
                <li key={n} className="text-muted-foreground">
                  • {n}
                </li>
              ))}
            </ul>
          )}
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
            {it.service_fee > 0 && (
              <div className="mt-1 text-xs text-muted-foreground">
                Splicer fee {money(it.service_fee, it.currency)} · you still save{" "}
                <span className="font-semibold text-foreground">{money(it.savings_after_fee, it.currency)}</span>
              </div>
            )}
          </div>
          <UnlockPanel itinerary={it} searchId={searchId} sandbox={sandbox} />
          {leg1.source !== "ignav" && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">Book both tickets here instead (beta)</summary>
              <div className="pt-2">
                <CheckoutPanel itinerary={it} passengers={passengers} sandbox={sandbox} />
              </div>
            </details>
          )}
        </div>
      </div>
    </Card>
  );
}
