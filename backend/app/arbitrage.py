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
from .matching import stop_label
from .models import AirportOut, FlightOffer, Itinerary, Money, RiskAssessment, StopOption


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
    fx=None,
    service_fee_cents: int = 0,
    min_after_fee_cents: int = 0,
) -> Optional[Itinerary]:
    """Return the priced itinerary, or None if it does not beat the baseline (and the fee).

    Legs priced in another currency are converted to the baseline currency when an
    FX table is supplied; otherwise they are skipped.
    """
    cur = baseline.currency
    legs_cents = []
    converted = False
    for leg in (conn.leg1, conn.leg2):
        if leg.currency == cur:
            legs_cents.append(leg.price_cents)
        elif fx is not None:
            c = fx.convert_cents(leg.price_cents, leg.currency, cur)
            if c is None:
                return None
            legs_cents.append(c)
            converted = True
        else:
            return None
    spliced = sum(legs_cents)
    savings = net_savings_cents(baseline.price_cents, *legs_cents)
    if savings <= 0:
        return None
    after_fee = savings - service_fee_cents
    if (service_fee_cents or min_after_fee_cents) and after_fee <= min_after_fee_cents:
        return None
    total = int((conn.leg2.arrives_at - conn.leg1.departs_at).total_seconds() // 60)
    return Itinerary(
        id=hashlib.sha1(f"{conn.leg1.id}+{conn.leg2.id}".encode()).hexdigest()[:16],
        mode=conn.mode,
        stop_nights=conn.stop_nights,
        stop_label=stop_label(conn.stop_nights),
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
            Money(amount=protection_cents / 100, currency=cur) if protection_cents is not None else None
        ),
        currency=cur,
        service_fee=service_fee_cents / 100,
        savings_after_fee=after_fee / 100,
        fx_converted=converted,
    )


def rank(itineraries: List[Itinerary], per_waypoint: int, limit: int) -> List[Itinerary]:
    """Sort by net savings descending (safer option wins ties).

    Each stop length keeps at most `per_waypoint` options through any one airport
    and `limit` overall, so cheap next-day options cannot crowd out same-day ones
    (or the reverse) and results stay geographically diverse.
    """
    key = lambda i: (-i.net_savings, -i.risk.score, i.total_duration_minutes)  # noqa: E731
    seen: Dict[tuple, int] = {}
    kept: Dict[int, int] = {}
    flights: set = set()
    out: List[Itinerary] = []
    for it in sorted(itineraries, key=key):
        # The same two flights can come back as separate listings: show them once (cheapest first).
        same = tuple((l.flight_number, l.departs_at) for l in it.legs)
        if same in flights:
            continue
        flights.add(same)
        slot = (it.stop_nights, it.waypoint.iata)
        if seen.get(slot, 0) >= per_waypoint or kept.get(it.stop_nights, 0) >= limit:
            continue
        seen[slot] = seen.get(slot, 0) + 1
        kept[it.stop_nights] = kept.get(it.stop_nights, 0) + 1
        out.append(it)
    return out


def stop_options(itineraries: List[Itinerary]) -> List[StopOption]:
    best: Dict[int, Itinerary] = {}
    count: Dict[int, int] = {}
    for it in itineraries:
        count[it.stop_nights] = count.get(it.stop_nights, 0) + 1
        if it.stop_nights not in best or it.net_savings > best[it.stop_nights].net_savings:
            best[it.stop_nights] = it
    return [
        StopOption(nights=n, label=stop_label(n), count=count[n], best_savings=b.net_savings,
                   best_spliced_price=b.spliced_price, currency=b.currency)
        for n, b in sorted(best.items())
    ]
