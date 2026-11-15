"""Search orchestration: wires Modules A-E into one pipeline."""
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
    WaypointOut,
)
from .providers.flights import FlightProvider
from .providers.services import InsuranceProvider, OnTimeProvider
from .waypoints import InMemoryWaypointRepository, Waypoint


class SplicerEngine:
    def __init__(
        self,
        settings: Settings,
        waypoints: InMemoryWaypointRepository,
        flights: FlightProvider,
        on_time: OnTimeProvider,
        insurance: InsuranceProvider,
    ):
        self.settings = settings
        self.waypoints = waypoints
        self.flights = flights
        self.on_time = on_time
        self.insurance = insurance

    async def search(self, req: SearchRequest) -> SearchResponse:
        origin = self.waypoints.get_airport(req.origin)
        dest = self.waypoints.get_airport(req.destination)

        tasks = [self._direction(origin, dest, req.departure_date, req)]
        if req.return_date:
            tasks.append(self._direction(dest, origin, req.return_date, req))
        results = await asyncio.gather(*tasks)

        return SearchResponse(
            query=req,
            outbound=results[0],
            inbound=results[1] if len(results) > 1 else None,
            meta=SearchMeta(
                inventory_source=self.flights.name,
                waypoint_source=self.waypoints.source,
                on_time_source=self.on_time.name,
                generated_at=datetime.now(timezone.utc),
            ),
        )

    async def _direction(self, origin: Airport, dest: Airport, on: date, req: SearchRequest) -> DirectionResult:
        s = self.settings
        loop = asyncio.get_running_loop()

        # Baseline C_dir: cheapest single-ticket fare, and the corridor's waypoints.
        baseline_task = self.flights.search(origin.iata, dest.iata, on, req.passengers, max_connections=1)
        waypoints_task = loop.run_in_executor(None, self.waypoints.find_waypoints, origin, dest)
        baseline_offers, waypoints = await asyncio.gather(baseline_task, waypoints_task)
        baseline = baseline_offers[0] if baseline_offers else None

        result = DirectionResult(
            origin=arbitrage.airport_out(origin),
            destination=arbitrage.airport_out(dest),
            date=on,
            distance_km=round(geo.haversine_km(origin.point, dest.point), 1),
            baseline=baseline,
            waypoints_considered=[
                WaypointOut(
                    airport=arbitrage.airport_out(w.airport),
                    cross_track_km=w.cross_track_km,
                    detour_ratio=w.detour_ratio,
                    traffic_score=w.traffic_score,
                )
                for w in waypoints
            ],
            combinations_evaluated=0,
            itineraries=[],
        )
        if baseline is None:
            return result  # nothing to arbitrage against

        per_hub = await asyncio.gather(
            *(self._splice_via(origin, w.airport, dest, on, req, baseline) for w in waypoints)
        )
        itineraries: List[Itinerary] = []
        for evaluated, found in per_hub:
            result.combinations_evaluated += evaluated
            itineraries.extend(found)
        result.itineraries = arbitrage.rank(itineraries, s.max_itineraries_per_waypoint, s.max_results)
        return result

    async def _splice_via(
        self, origin: Airport, hub: Airport, dest: Airport, on: date, req: SearchRequest, baseline: FlightOffer
    ) -> Tuple[int, List[Itinerary]]:
        s = self.settings
        leg1 = await self.flights.search(origin.iata, hub.iata, on, req.passengers, max_connections=0)
        if not leg1:
            return 0, []

        # Leg 2 can depart on any hub-local date the layover window can reach.
        max_layover = s.stopover_max_layover if req.stopover_mode else s.max_layover
        hub_tz = ZoneInfo(hub.tz)
        first = min(o.arrives_at for o in leg1).astimezone(hub_tz).date()
        last = (max(o.arrives_at for o in leg1) + timedelta(minutes=max_layover)).astimezone(hub_tz).date()
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        leg2_by_day = await asyncio.gather(
            *(self.flights.search(hub.iata, dest.iata, d, req.passengers, max_connections=0) for d in days)
        )
        leg2 = [o for day in leg2_by_day for o in day]
        if not leg2:
            return 0, []

        mct = self_transfer_mct(origin, hub, dest, s)
        connections: List[Connection] = match_connections(leg1, leg2, mct, s, req.stopover_mode)

        # Price first, then fetch on-time data only for inbound flights that survive.
        profitable = [
            c
            for c in connections
            if arbitrage.net_savings_cents(baseline.price_cents, c.leg1.price_cents, c.leg2.price_cents) > 0
            and c.leg1.currency == baseline.currency
        ]
        inbound = {c.leg1.id: c.leg1 for c in profitable}
        rates = await asyncio.gather(*(self.on_time.on_time_rate(o) for o in inbound.values()))
        otp = dict(zip(inbound.keys(), rates))

        found: List[Itinerary] = []
        for c in profitable:
            assessment = risk.assess(c.layover_minutes, c.mct_minutes, otp[c.leg1.id])
            quote = self.insurance.quote_cents(c.leg1.price_cents + c.leg2.price_cents, assessment.score)
            it = arbitrage.build_itinerary(c, hub, baseline, assessment, quote)
            if it:
                found.append(it)
        return len(leg1) * len(leg2), found
