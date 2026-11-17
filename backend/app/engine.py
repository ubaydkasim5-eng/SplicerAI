"""Search orchestration: the two-pass splice search from the strategy.

  0. Baseline       - one live search for the normal single-ticket fare.
  1. Pass 1 (free)  - shortlist split points from fare memory, the route map and
                      the corridor prior (app/planner.py). No paid searches.
  2. Pass 2 (paid)  - price leg 1 to every finalist at once, drop any hub whose
                      cheapest first leg already costs as much as the baseline,
                      then price leg 2 only for the survivors, cheapest first,
                      inside a hard per-direction request budget.
  3. Match, score, check visa, apply the service fee, rank.

Every live price lands in fare memory, so the next search is cheaper.
"""
import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import arbitrage, geo, risk
from .config import Settings
from .data.airports import Airport
from .matching import Connection, match_connections, self_transfer_mct
from .models import (
    DirectionResult,
    FlightOffer,
    Itinerary,
    SearchMeta,
    SearchRequest,
    SearchResponse,
    VisaStatus,
    WaypointOut,
)
from .planner import Candidate, Pass1Planner
from .providers.flights import REQUEST_COUNTER, FlightProvider
from .providers.services import InsuranceProvider, OnTimeProvider
from .waypoints import InMemoryWaypointRepository


class SplicerEngine:
    def __init__(
        self,
        settings: Settings,
        waypoints: InMemoryWaypointRepository,
        flights: FlightProvider,
        on_time: OnTimeProvider,
        insurance: InsuranceProvider,
        fare_memory=None,
        route_map=None,
        fx=None,
        visa=None,
        telemetry=None,
    ):
        self.settings = settings
        self.waypoints = waypoints
        self.flights = flights
        self.on_time = on_time
        self.insurance = insurance
        self.memory = fare_memory
        self.fx = fx
        self.visa = visa
        self.telemetry = telemetry
        self.planner = Pass1Planner(settings, waypoints, fare_memory, route_map)

    # ------------------------------------------------------------------ helpers

    def _in(self, cents: int, cur: str, target: str) -> Optional[int]:
        if cur == target:
            return cents
        return self.fx.convert_cents(cents, cur, target) if self.fx else None

    def _usd_pp(self, offer: FlightOffer, passengers: int) -> Optional[int]:
        if self.fx is None:
            return offer.price_cents // passengers if offer.currency == "USD" else None
        usd = self.fx.to_usd_cents(offer.price_cents, offer.currency)
        return None if usd is None else usd // passengers

    # ------------------------------------------------------------------ search

    async def search(self, req: SearchRequest) -> SearchResponse:
        origin = self.waypoints.get_airport(req.origin)
        dest = self.waypoints.get_airport(req.destination)

        tasks = [self._direction(origin, dest, req.departure_date, req)]
        if req.return_date:
            tasks.append(self._direction(dest, origin, req.return_date, req))
        results = await asyncio.gather(*tasks)

        search_id = None
        if self.telemetry is not None:
            its = [i for r in results for i in r.itineraries]
            search_id = self.telemetry.search(
                req.origin, req.destination, req.departure_date, self.flights.name,
                sum(r.provider_requests for r in results),
                sum(1 for r in results for w in r.waypoints_considered if w.priced),
                len(its), max((i.savings_pct for i in its), default=None),
            )

        return SearchResponse(
            query=req,
            outbound=results[0],
            inbound=results[1] if len(results) > 1 else None,
            meta=SearchMeta(
                inventory_source=self.flights.name,
                waypoint_source=self.waypoints.source,
                on_time_source=self.on_time.name,
                generated_at=datetime.now(timezone.utc),
                fx_source=self.fx.source if self.fx else "n/a",
                fare_memory_observations=self.memory.size() if self.memory else 0,
                search_id=search_id,
            ),
        )

    async def _direction(self, origin: Airport, dest: Airport, on: date, req: SearchRequest) -> DirectionResult:
        s = self.settings
        counter = [0]
        REQUEST_COUNTER.set(counter)
        loop = asyncio.get_running_loop()

        baseline_offers = await self.flights.search(
            origin.iata, dest.iata, on, req.passengers, max_connections=s.baseline_max_connections
        )
        baseline = baseline_offers[0] if baseline_offers else None
        baseline_usd = self._usd_pp(baseline, req.passengers) if baseline else None

        candidates: List[Candidate] = await loop.run_in_executor(
            None, self.planner.plan, origin, dest, on, baseline_usd
        )
        result = DirectionResult(
            origin=arbitrage.airport_out(origin),
            destination=arbitrage.airport_out(dest),
            date=on,
            distance_km=round(geo.haversine_km(origin.point, dest.point), 1),
            baseline=baseline,
            waypoints_considered=[],
            combinations_evaluated=0,
            itineraries=[],
        )
        if baseline is None:
            result.waypoints_considered = [self._wp_out(c, priced=False) for c in candidates]
            result.provider_requests = counter[0]
            return result  # nothing to beat

        # ---- Pass 2a: first legs to every finalist, all at once.
        leg1_lists = await asyncio.gather(
            *(self.flights.search(origin.iata, c.waypoint.airport.iata, on, req.passengers,
                                  max_connections=s.leg_max_connections) for c in candidates)
        )
        survivors: List[Tuple[int, Candidate, List[FlightOffer]]] = []
        for c, leg1 in zip(candidates, leg1_lists):
            prices = [p for p in (self._in(o.price_cents, o.currency, baseline.currency) for o in leg1) if p is not None]
            if prices and min(prices) < baseline.price_cents:
                survivors.append((min(prices), c, leg1))
        survivors.sort(key=lambda t: t[0])
        nights = self._allowed_nights(req)

        # ---- Pass 2b: second legs, cheapest first leg first, inside the request budget.
        plans = []
        budget = s.max_requests_per_direction - counter[0]
        for _, c, leg1 in survivors:
            days = self._leg2_days(c.waypoint.airport, leg1, nights)
            if len(days) > budget:
                continue
            budget -= len(days)
            plans.append((c, leg1, days))
        priced = {c.waypoint.airport.iata for c, _, _ in plans}
        per_hub = await asyncio.gather(
            *(self._splice_via(origin, c.waypoint.airport, dest, leg1, days, req, baseline, nights)
              for c, leg1, days in plans)
        )

        itineraries: List[Itinerary] = []
        for evaluated, found in per_hub:
            result.combinations_evaluated += evaluated
            itineraries.extend(found)

        if self.visa is not None:
            for it in itineraries:
                it.visa = self.visa.check(req.nationality, it.waypoint.country)
            if req.nationality and s.hide_visa_blocked:
                kept = [i for i in itineraries if i.visa.status != VisaStatus.blocked]
                result.hidden_by_visa = len(itineraries) - len(kept)
                itineraries = kept

        result.itineraries = arbitrage.rank(itineraries, s.max_itineraries_per_waypoint, s.max_results)
        result.stop_options = arbitrage.stop_options(result.itineraries)
        result.waypoints_considered = [self._wp_out(c, c.waypoint.airport.iata in priced) for c in candidates]
        result.provider_requests = counter[0]
        return result

    def _allowed_nights(self, req: SearchRequest) -> List[int]:
        all_nights = list(range(self.settings.max_stop_nights + 1))
        if not req.stop_nights:
            return all_nights
        return [n for n in req.stop_nights if n in all_nights] or all_nights

    def _leg2_days(self, hub: Airport, leg1: List[FlightOffer], nights: List[int]) -> List[date]:
        """Hub-local dates a second ticket could leave on, for the stop lengths asked for.

        Asking for "next day" only searches the day after landing, so a narrower
        request costs fewer paid searches.
        """
        hub_tz = ZoneInfo(hub.tz)
        landed = {o.arrives_at.astimezone(hub_tz).date() for o in leg1}
        offsets = set(nights)
        if 0 in offsets:
            offsets.add(1)   # an overnight wait in the airport leaves the next calendar day
        return sorted({d + timedelta(days=n) for d in landed for n in offsets})

    @staticmethod
    def _wp_out(c: Candidate, priced: bool) -> WaypointOut:
        w = c.waypoint
        return WaypointOut(
            airport=arbitrage.airport_out(w.airport),
            cross_track_km=w.cross_track_km,
            detour_ratio=w.detour_ratio,
            traffic_score=w.traffic_score,
            weekly_frequency=w.weekly_frequency,
            selected_by=c.selected_by,
            estimated_total_usd=None if c.est_usd_cents_pp is None else c.est_usd_cents_pp / 100,
            priced=priced,
        )

    async def _splice_via(
        self, origin: Airport, hub: Airport, dest: Airport, leg1: List[FlightOffer], days: List[date],
        req: SearchRequest, baseline: FlightOffer, nights: List[int],
    ) -> Tuple[int, List[Itinerary]]:
        s = self.settings
        leg2_by_day = await asyncio.gather(
            *(self.flights.search(hub.iata, dest.iata, d, req.passengers, max_connections=s.leg_max_connections)
              for d in days)
        )
        leg2 = [o for day in leg2_by_day for o in day]
        if not leg2:
            return 0, []

        mct = self_transfer_mct(origin, hub, dest, s)
        connections: List[Connection] = match_connections(
            leg1, leg2, mct, s, same_currency_only=self.fx is None, hub_tz=hub.tz, allowed_nights=nights
        )

        def total(c: Connection) -> Optional[int]:
            a = self._in(c.leg1.price_cents, c.leg1.currency, baseline.currency)
            b = self._in(c.leg2.price_cents, c.leg2.currency, baseline.currency)
            return None if a is None or b is None else a + b

        # Price first, then fetch on-time data only for inbound flights that survive.
        profitable = [c for c in connections if (t := total(c)) is not None and t < baseline.price_cents]
        inbound = {c.leg1.id: c.leg1 for c in profitable}
        rates = await asyncio.gather(*(self.on_time.on_time_rate(o) for o in inbound.values()))
        otp = dict(zip(inbound.keys(), rates))

        fee = self._fee_cents(baseline.currency)
        min_after = self._in(int(round(s.min_savings_after_fee_usd * 100)), "USD", baseline.currency) or 0
        found: List[Itinerary] = []
        for c in profitable:
            assessment = risk.assess(c.layover_minutes, c.mct_minutes, otp[c.leg1.id])
            quote = self.insurance.quote_cents(total(c), assessment.score)
            it = arbitrage.build_itinerary(c, hub, baseline, assessment, quote, self.fx, fee, min_after)
            if it:
                it.notices = self._notices(it, hub)
                found.append(it)
        return len(leg1) * len(leg2), found

    def _fee_cents(self, currency: str) -> int:
        usd = int(round(self.settings.service_fee_usd * 100))
        return (self._in(usd, "USD", currency) or usd) if usd else 0

    @staticmethod
    def _notices(it: Itinerary, hub: Airport) -> List[str]:
        l1, l2 = it.legs
        out = [f"Two separate tickets: collect your bags in {hub.city} and check in again for ticket 2"]
        if l1.checked_bags and l2.checked_bags == 0:
            out.append("Ticket 2 includes no checked bag; add one when booking")
        if it.stop_nights == 0 and it.layover_minutes > 8 * 60:
            out.append(f"Long wait in {hub.city} ({it.layover_minutes // 60} h); you can leave the airport if entry rules allow")
        tz = ZoneInfo(hub.tz)
        overnight = l2.departs_at.astimezone(tz).date() != l1.arrives_at.astimezone(tz).date()
        if it.stop_nights == 0 and overnight:
            out.append("Overnight wait; consider an airport hotel")
        if it.stop_nights >= 1:
            n = it.stop_nights
            out.append(f"{n} night{'s' if n > 1 else ''} in {hub.city}; hotel not included")
        if it.fx_converted:
            out.append("One ticket is priced in another currency; total converted at today's rate")
        if l1.stops or l2.stops:
            out.append("A ticket includes its own airline connection")
        return out
