"""Round-trip splits: return searches only.

Long-haul airlines price a one-way ticket at nearly the round-trip fare, so
splits built from one-way tickets can never use the round-trip discount on the
long leg. A round-trip split buys two regular round trips instead:

  Ticket A  home <-> hub          on the traveller's own dates
  Ticket B  hub  <-> destination  timed to fit inside ticket A

Ticket B goes out the day ticket A lands at the hub or the next day, and comes
back the day ticket A leaves the hub or the day before. When that moves the
traveller's dates, every change is spelled out.

The hubs are the major gateways nearest the destination (Dubai and Doha for
Pakistan, Singapore for Australia...).
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import geo, links, risk
from .arbitrage import airport_out
from .config import Settings
from .data.airports import Airport
from .matching import classify, self_transfer_mct, stop_label
from .models import RiskAssessment, RoundTripSplice, TripFare
from .waypoints import rank_hubs

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _fmt(d: date) -> str:
    return f"{MONTHS[d.month - 1]} {d.day}"


def _local_date(iso: str) -> date:
    return datetime.fromisoformat(iso[:16]).date()


def gateway_hubs(origin: Airport, dest: Airport, airports, settings: Settings) -> List[Airport]:
    """Major hubs nearest the destination, that are not in either end's city."""
    hubs = [w.airport for w in rank_hubs(origin, dest, airports, settings)]
    hubs.sort(key=lambda h: (geo.haversine_km(h.point, dest.point), h.iata))
    return hubs[: settings.rt_split_hubs]


def ticket_b_dates(a: TripFare, hub: Airport, back: date) -> List[Tuple[date, date]]:
    """Out/back date pairs for ticket B that can fit inside ticket A."""
    tz = ZoneInfo(hub.tz)
    landed = a.outbound.arrives_at.astimezone(tz).date()
    leaves = a.inbound.departs_at.astimezone(tz).date()
    outs = [landed, landed + timedelta(days=1)]
    backs = [leaves, leaves - timedelta(days=1)]
    return [(o, b) for o in outs for b in backs if b > o]


def avoids(fare: TripFare, places: frozenset) -> bool:
    """A ticket that connects through the other end of the trip is a backtrack."""
    return not places.intersection(fare.outbound.via) and not places.intersection(fare.inbound.via)


@dataclass
class Match:
    hub: Airport
    a: TripFare
    b: TripFare
    out_layover: int
    out_nights: int
    back_layover: int
    back_nights: int
    mct: int


def match(origin: Airport, hub: Airport, dest: Airport, a_fares: List[TripFare], b_fares: List[TripFare],
          settings: Settings) -> List[Match]:
    """Every A x B pair whose connections at the hub are legal same-day or next-day stops."""
    tz = ZoneInfo(hub.tz)
    mct = self_transfer_mct(origin, hub, dest, settings)
    floor = mct + settings.safety_buffer
    out: List[Match] = []
    for a in a_fares:
        for b in b_fares:
            # Out: land at the hub on ticket A, leave on ticket B.
            lay_out = int((b.outbound.departs_at - a.outbound.arrives_at).total_seconds() // 60)
            n_out = (b.outbound.departs_at.astimezone(tz).date() - a.outbound.arrives_at.astimezone(tz).date()).days
            # Back: land at the hub on ticket B, leave on ticket A.
            lay_back = int((a.inbound.departs_at - b.inbound.arrives_at).total_seconds() // 60)
            n_back = (a.inbound.departs_at.astimezone(tz).date() - b.inbound.arrives_at.astimezone(tz).date()).days
            if lay_out <= 0 or lay_back <= 0:
                continue
            intl = origin.country != hub.country or dest.country != hub.country
            bo = classify(lay_out, n_out, floor, settings, intl)
            bb = classify(lay_back, n_back, floor, settings, intl)
            if bo is None or bb is None:
                continue
            out.append(Match(hub, a, b, lay_out, bo, lay_back, bb, mct))
    return out


def date_changes(m: Match, dest: Airport, requested_back: date, regular: Optional[TripFare]) -> List[str]:
    """Plain-language differences from the dates the traveller asked for."""
    changes = []
    leave = _local_date(m.b.inbound.departs_local)
    if leave != requested_back:
        days = (requested_back - leave).days
        when = f"{abs(days)} day{'s' if abs(days) > 1 else ''} {'earlier' if days > 0 else 'later'}"
        changes.append(f"Leave {dest.city} on {_fmt(leave)} instead of {_fmt(requested_back)} ({when})")
    if regular is not None:
        arrive, usual = _local_date(m.b.outbound.arrives_local), _local_date(regular.outbound.arrives_local)
        if arrive > usual:
            n = (arrive - usual).days
            changes.append(f"Arrive in {dest.city} on {_fmt(arrive)}, {n} day{'s' if n > 1 else ''} "
                           f"later than the regular ticket")
        home, usual_home = _local_date(m.a.inbound.arrives_local), _local_date(regular.inbound.arrives_local)
        if home > usual_home:
            n = (home - usual_home).days
            changes.append(f"Get home on {_fmt(home)}, {n} day{'s' if n > 1 else ''} later than the regular ticket")
    return changes


def combined_risk(out: RiskAssessment, back: RiskAssessment) -> RiskAssessment:
    """The weaker of the two connections sets the badge; both sets of reasons are kept."""
    worst = out if out.score <= back.score else back
    return RiskAssessment(
        level=worst.level, score=worst.score, buffer_minutes=min(out.buffer_minutes, back.buffer_minutes),
        on_time_rate=worst.on_time_rate,
        miss_chance=worst.miss_chance, history=worst.history,
        reasons=[f"Going out: {r}" for r in out.reasons] + [f"Coming back: {r}" for r in back.reasons],
    )


def build(m: Match, origin: Airport, dest: Airport, total_cents: int, baseline_cents: int, baseline_kind: str,
          currency: str, requested_back: date, regular: Optional[TripFare],
          risk_out: RiskAssessment, risk_back: RiskAssessment) -> RoundTripSplice:
    hub = m.hub
    saving = baseline_cents - total_cents
    notices = [
        f"Two separate round-trip tickets: {origin.city} ⇄ {hub.city} and {hub.city} ⇄ {dest.city}",
        "Miss any flight on a ticket and the airline will usually cancel the rest of that ticket, "
        "including your flight home. Neither airline will rebook you for free.",
        f"Collect your bags in {hub.city} and check in again, both ways; you pass through {hub.city} immigration",
    ]
    if m.out_nights:
        notices.append(f"Overnight in {hub.city} on the way out; hotel not included")
    if m.back_nights:
        notices.append(f"Overnight in {hub.city} on the way back; hotel not included")
    b_out, b_back = _local_date(m.b.outbound.departs_local), _local_date(m.b.inbound.departs_local)
    a_out, a_back = _local_date(m.a.outbound.departs_local), _local_date(m.a.inbound.departs_local)
    return RoundTripSplice(
        id=f"rts_{m.a.id}_{m.b.id}",
        hub=airport_out(hub),
        to_hub=m.a,
        hub_to_destination=m.b,
        total=total_cents / 100,
        currency=currency,
        baseline=baseline_cents / 100,
        baseline_kind=baseline_kind,
        savings=saving / 100,
        savings_pct=round(100 * saving / baseline_cents, 1),
        outbound_layover_minutes=m.out_layover,
        outbound_stop_label=stop_label(m.out_nights),
        return_layover_minutes=m.back_layover,
        return_stop_label=stop_label(m.back_nights),
        mct_minutes=m.mct,
        risk=combined_risk(risk_out, risk_back),
        date_changes=date_changes(m, dest, requested_back, regular),
        to_hub_links=links.round_trip_links(origin.iata, hub.iata, a_out, a_back),
        hub_to_destination_links=links.round_trip_links(hub.iata, dest.iata, b_out, b_back),
        notices=notices,
    )


def trip_minutes(s: RoundTripSplice) -> int:
    """Door to door both ways, including the changes at the hub."""
    a, b = s.to_hub, s.hub_to_destination
    out = (b.outbound.arrives_at - a.outbound.departs_at).total_seconds()
    back = (a.inbound.arrives_at - b.inbound.departs_at).total_seconds()
    return int((out + back) // 60)


def _select(splits, key, per_hub: int, limit: int) -> List[RoundTripSplice]:
    seen, out, pairs = {}, [], set()
    for s in sorted(splits, key=key):
        pair = (s.to_hub.id, s.hub_to_destination.id)
        if pair in pairs or seen.get(s.hub.iata, 0) >= per_hub:
            continue
        pairs.add(pair)
        seen[s.hub.iata] = seen.get(s.hub.iata, 0) + 1
        out.append(s)
        if len(out) >= limit:
            break
    return out


def rank(splits: List[RoundTripSplice], per_hub: int, limit: int) -> List[RoundTripSplice]:
    """Biggest saving first, merged with the best-value and fastest splits so those are never cut."""
    by_saving = lambda s: (-s.savings, len(s.date_changes), -s.risk.score)  # noqa: E731
    by_value = lambda s: (s.total + 20.0 * trip_minutes(s) / 60, len(s.date_changes))  # noqa: E731
    by_time = lambda s: (trip_minutes(s), -s.savings)  # noqa: E731
    out: dict = {}
    for key in (by_saving, by_value, by_time):
        for s in _select(splits, key, per_hub, limit):
            out.setdefault(s.id, s)
    return sorted(out.values(), key=by_saving)
