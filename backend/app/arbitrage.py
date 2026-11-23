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


HOUR_VALUE = 10.0   # same trade-off as the "Best overall" sort on the site and value_hour_usd


def value(it: Itinerary) -> float:
    """Price plus time, so a slightly dearer but much faster split can still rank.

    With a value breakdown (app/value.py) the price also carries the split's risk and
    hassle costs, so this shortlist is the "Best overall" one.
    """
    price = it.value.effective_price if it.value is not None else it.spliced_price
    return price + HOUR_VALUE * it.total_duration_minutes / 60


def _select(itineraries: List[Itinerary], key, per_waypoint: int, limit: int) -> List[Itinerary]:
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


def rank(itineraries: List[Itinerary], per_waypoint: int, limit: int) -> List[Itinerary]:
    """The splits worth showing, biggest saving first.

    Three shortlists are merged so no kind of opportunity is lost: the biggest
    savings (the original list), the best value (price plus time) and the fastest.
    Each keeps at most `per_waypoint` options per airport and stop length and
    `limit` per stop length, so results stay varied.
    """
    by_saving = lambda i: (-i.net_savings, -i.risk.score, i.total_duration_minutes)  # noqa: E731
    by_value = lambda i: (value(i), -i.risk.score)  # noqa: E731
    by_time = lambda i: (i.total_duration_minutes, -i.net_savings)  # noqa: E731
    out: Dict[str, Itinerary] = {}
    flights: set = set()
    for key in (by_saving, by_value, by_time):
        for it in _select(itineraries, key, per_waypoint, limit):
            same = tuple((l.flight_number, l.departs_at) for l in it.legs)
            if it.id not in out and same not in flights:
                out[it.id] = it
                flights.add(same)
    return sorted(out.values(), key=by_saving)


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
