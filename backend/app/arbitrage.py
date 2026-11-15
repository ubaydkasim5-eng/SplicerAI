"""Module E: financial arbitrage & optimization calculator.

    C_spliced = Price(Leg 1) + Price(Leg 2)
    S         = C_dir - C_spliced

Only itineraries with S > 0 are kept, sorted by S descending. All arithmetic is
done in integer cents.
"""
import hashlib
from typing import Callable, Dict, List, Optional

from .data.airports import Airport
from .matching import Connection
from .models import AirportOut, FlightOffer, Itinerary, Money, RiskAssessment


def airport_out(a: Airport) -> AirportOut:
    return AirportOut(iata=a.iata, name=a.name, city=a.city, country=a.country, lat=a.lat, lon=a.lon)


def net_savings_cents(direct_cents: int, leg1_cents: int, leg2_cents: int) -> int:
    return direct_cents - (leg1_cents + leg2_cents)


def build_itinerary(
    conn: Connection,
    hub: Airport,
    baseline: FlightOffer,
    risk: RiskAssessment,
    protection_cents: Optional[int],
) -> Optional[Itinerary]:
    """Return the priced itinerary, or None if it does not beat the baseline."""
    if conn.leg1.currency != baseline.currency:
        return None
    spliced = conn.leg1.price_cents + conn.leg2.price_cents
    savings = net_savings_cents(baseline.price_cents, conn.leg1.price_cents, conn.leg2.price_cents)
    if savings <= 0:
        return None
    total = int((conn.leg2.arrives_at - conn.leg1.departs_at).total_seconds() // 60)
    return Itinerary(
        id=hashlib.sha1(f"{conn.leg1.id}+{conn.leg2.id}".encode()).hexdigest()[:16],
        waypoint=airport_out(hub),
        legs=[conn.leg1, conn.leg2],
        layover_minutes=conn.layover_minutes,
        mct_minutes=conn.mct_minutes,
        total_duration_minutes=total,
        risk=risk,
        direct_price=baseline.price_cents / 100,
        spliced_price=spliced / 100,
        net_savings=savings / 100,
        savings_pct=round(100 * savings / baseline.price_cents, 1),
        protection_quote=(
            Money(amount=protection_cents / 100, currency=baseline.currency)
            if protection_cents is not None
            else None
        ),
        currency=baseline.currency,
    )


def rank(itineraries: List[Itinerary], per_waypoint: int, limit: int) -> List[Itinerary]:
    """Sort by net savings descending (safer option wins ties), keeping at most
    `per_waypoint` options through any one airport so results stay diverse."""
    ordered = sorted(itineraries, key=lambda i: (-i.net_savings, -i.risk.score, i.total_duration_minutes))
    seen: Dict[str, int] = {}
    out: List[Itinerary] = []
    for it in ordered:
        n = seen.get(it.waypoint.iata, 0)
        if n >= per_waypoint:
            continue
        seen[it.waypoint.iata] = n + 1
        out.append(it)
        if len(out) >= limit:
            break
    return out
