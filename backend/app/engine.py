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

from . import value as valuation
from . import convenience, regions, arbitrage, geo, links, metros, pricing, risk, roundtrip, transfer
from .config import Settings
from .data.airports import Airport
from .matching import Connection, match_connections, self_transfer_mct
from .models import (
    DirectionResult,
    FlightOffer,
    Itinerary,
    SearchMeta,
    SearchRequest,
    RoundTripSplice,
    SearchResponse,
    TripContext,
    TripFare,
    TripSummary,
    VisaStatus,
    WaypointOut,
    PriceHint,
    RegularOption,
    QuickFares,
    FareGrid,
    GridCell,
)
from .planner import Candidate, Pass1Planner
from .providers.flights import CHECKED_BAGS, REQUEST_COUNTER, FlightProvider
from .providers.services import InsuranceProvider, OnTimeProvider
from .waypoints import InMemoryWaypointRepository
from .weather import ForecastProvider, NoForecast, WeatherTable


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
        hints=None,
        transfers: Optional[transfer.TransferData] = None,
        weather: Optional[WeatherTable] = None,
        forecast: Optional[ForecastProvider] = None,
        predictions=None,
        wins=None,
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
        self.hints = hints
        self.transfers = transfers or transfer.TransferData()
        self.weather = weather or WeatherTable()
        self.forecast = forecast or NoForecast()
        self.predictions = predictions
        self.wins = wins
        self._forecasts: dict = {}
        self.planner = Pass1Planner(settings, waypoints, fare_memory, route_map, wins)
        self._areas: dict = {}

    # ------------------------------------------------------------------ backtracking

    AREA_KM = 80.0   # airports this close count as the same city (LHR/LGW/STN, JFK/EWR/LGA)

    def _area(self, ap: Airport) -> frozenset:
        """Codes of every airport within AREA_KM of `ap`, including itself."""
        hit = self._areas.get(ap.iata)
        if hit is None:
            hit = frozenset(
                a.iata for a in self.waypoints.all_airports()
                if a.iata == ap.iata or geo.haversine_km(ap.point, a.point) <= self.AREA_KM
            )
            self._areas[ap.iata] = hit
        return hit

    def _nearby(self, ap: Airport, req: SearchRequest) -> List[Airport]:
        """Other airports in `ap`'s metro area, when the search asked for them."""
        if not req.nearby or self.settings.nearby_airports <= 0:
            return []
        return metros.nearby(ap, {a.iata: a for a in self.waypoints.all_airports()}, self.settings.nearby_airports)

    def _short(self, iata: str) -> str:
        """'Love Field (DAL)': how an airport is named in a trick label."""
        try:
            ap = self.waypoints.get_airport(iata)
        except KeyError:
            return iata
        name = ap.name
        for cut in (" International Airport", " Intl Airport", " International", " Intl", " Airport"):
            name = name.replace(cut, "")
        name = name.strip()
        city = (ap.city or "").split(",")[0].strip()
        if city and city.lower() not in name.lower():
            name = f"{city} {name}".strip()
        return f"{name or iata} ({iata})"

    @staticmethod
    def drop_backtracks(offers: List[FlightOffer], ends: frozenset) -> List[FlightOffer]:
        """Remove tickets that connect through the trip's start or end city.

        A ticket New York -> Delhi -> Halwara used as the first half of a New York ->
        Delhi split flies over the destination and back again: never a real saving.
        """
        return [o for o in offers if not ends.intersection(o.via)]

    # ------------------------------------------------------------------ helpers

    @staticmethod
    async def _bounded(coro, seconds: float, default):
        """Wait at most `seconds` for a price request; on timeout carry on without it.

        The request itself keeps running (the provider shields it) and fills the cache.
        """
        try:
            return await asyncio.wait_for(coro, seconds)
        except asyncio.TimeoutError:
            return default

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
        # Every ticket priced with the same bags, so splits and regular fares compare fairly.
        CHECKED_BAGS.set(req.passengers if req.checked_bag else 0)

        tasks = [self._direction(origin, dest, req.departure_date, req)]
        if req.return_date:
            # Return trips run their own logic as well: the regular round trip to beat,
            # and round-trip splits through gateway hubs.
            tasks.append(self._direction(dest, origin, req.return_date, req))
            tasks.append(self._round_trip(origin, dest, req))
            tasks.append(self._round_trip_split_fares(origin, dest, req))
        results = await asyncio.gather(*tasks)
        trip = None
        rt_splits: List[RoundTripSplice] = []
        split_fares: list = []
        if req.return_date:
            split_fares, split_requests = results.pop()
            round_trips, rt_requests = results.pop()
            results[0].provider_requests += rt_requests + split_requests
            trip = self._whole_trip(results[0], results[1], round_trips, req)
            rt_splits = await self._round_trip_splits(origin, dest, req, split_fares, trip)

        search_id = None
        if self.telemetry is not None:
            its = [i for r in results for i in r.itineraries]
            search_id = self.telemetry.search(
                req.origin, req.destination, req.departure_date, self.flights.name,
                sum(r.provider_requests for r in results),
                sum(1 for r in results for w in r.waypoints_considered if w.priced),
                len(its), max((i.savings_pct for i in its), default=None),
            )

        if self.predictions is not None:
            for r in results:
                self.predictions.log_shown(search_id, req, r.itineraries)

        hints = await self._price_hints(origin, dest, req, results, trip, split_fares)

        return SearchResponse(
            query=req,
            outbound=results[0],
            inbound=results[1] if len(results) > 1 else None,
            trip=trip,
            round_trip_splits=rt_splits,
            price_hints=hints,
            meta=SearchMeta(
                inventory_source=self.flights.name,
                waypoint_source=self.waypoints.source,
                on_time_source=self.on_time.name,
                generated_at=datetime.now(timezone.utc),
                fx_source=self.fx.source if self.fx else "n/a",
                fare_memory_observations=self.memory.size() if self.memory else 0,
                search_id=search_id,
                prices_checked_at=self._oldest_price(results, trip, rt_splits),
            ),
        )

    @staticmethod
    def _oldest_price(results, trip, rt_splits) -> Optional[datetime]:
        """When the oldest price on the page was seen: the honest 'prices checked' time."""
        flights = []
        for r in results:
            if r.baseline:
                flights.append(r.baseline)
            for it in r.itineraries:
                flights.extend(it.legs)
        if trip and trip.round_trip:
            flights += [trip.round_trip.outbound, trip.round_trip.inbound]
        for s in rt_splits:
            flights += [s.to_hub.outbound, s.hub_to_destination.outbound]
        seen = [f.observed_at for f in flights if f.observed_at]
        return min(seen) if seen else None

    async def _price_hints(self, origin: Airport, dest: Airport, req: SearchRequest, results, trip,
                           split_fares) -> List[PriceHint]:
        """Cached fares from elsewhere that beat our live price by 3%+. Free leads, never bookable offers."""
        if self.hints is None or req.checked_bag:   # cached fares rarely include bags: not comparable
            return []
        pax = req.passengers
        checks = []   # (origin, dest, back, label, live total, currency)
        if req.return_date:
            if trip and trip.baseline:
                checks.append((origin.iata, dest.iata, req.return_date, "Whole trip, one ticket",
                               trip.baseline, trip.currency))
            for hub, a, _ in split_fares:
                if a:
                    checks.append((origin.iata, hub.iata, req.return_date, f"Ticket A to {hub.city}",
                                   a[0].price, a[0].currency))
        elif results[0].baseline:
            b = results[0].baseline
            checks.append((origin.iata, dest.iata, None, "One ticket", b.price, b.currency))
        found = await asyncio.gather(*(
            self.hints.cheapest(o, d, req.departure_date, back, label) for o, d, back, label, _, _ in checks
        ))
        out = []
        for hint, (_, _, _, _, live, cur) in zip(found, checks):
            if hint is None:
                continue
            live_usd = self._in(int(round(live * 100)), cur, "USD")
            if live_usd is None:
                continue
            live_pp = live_usd / 100 / pax
            if hint.price < live_pp * 0.97:
                out.append(hint.model_copy(update={"live_price": round(live_pp, 2)}))
        return out

    @staticmethod
    def _alternatives(offers: List[FlightOffer]) -> List[RegularOption]:
        """Up to three other regular tickets from the baseline search, at no extra cost:
        the cheapest nonstop (when the cheapest ticket connects), the fastest, the next cheapest."""
        if len(offers) < 2:
            return []
        best, rest = offers[0], offers[1:]
        out: List[RegularOption] = []
        taken = {(best.flight_number, best.departs_at)}

        def add(tag: str, f: Optional[FlightOffer]):
            if f is not None and (f.flight_number, f.departs_at) not in taken:
                taken.add((f.flight_number, f.departs_at))
                out.append(RegularOption(tag=tag, flight=f))

        if best.stops > 0:
            add("Cheapest nonstop", next((f for f in rest if f.stops == 0), None))
        fastest = min(rest, key=lambda f: (f.duration_minutes, f.price_cents))
        if fastest.duration_minutes < best.duration_minutes:
            add("Fastest", fastest)
        add("Next cheapest", next((f for f in rest if (f.flight_number, f.departs_at) not in taken), None))
        return out[:3]

    async def fare_grid(self, req: SearchRequest) -> FareGrid:
        """Cheapest regular fare for every date combination within +/- flex_days.

        One calendar request covers every departure date for one trip length, so a one-way
        grid is 1 request and a round-trip grid is one per trip length (5 for +/-1, 9 for +/-2).
        """
        f = max(1, req.flex_days)
        CHECKED_BAGS.set(req.passengers if req.checked_bag else 0)
        counter = [0]
        REQUEST_COUNTER.set(counter)
        s = self.settings
        d0, r0 = req.departure_date, req.return_date
        start, end = d0 - timedelta(days=f), d0 + timedelta(days=f)
        today = date.today()
        start = max(start, today)
        deps = [start + timedelta(days=i) for i in range((end - start).days + 1)]

        def cal(stay):
            return self._bounded(self.flights.cheapest_dates(
                req.origin, req.destination, start, end, stay, req.passengers, s.baseline_max_connections),
                s.baseline_deadline_seconds, [])

        if r0 is None:
            rows = await cal(None)
            rets: List[date] = []
        else:
            rets = [r0 + timedelta(days=i) for i in range(-f, f + 1)]
            stays = sorted({(r - d).days for d in deps for r in rets if (r - d).days >= 0})
            got = await asyncio.gather(*(cal(st) for st in stays))
            rows = [row for g in got for row in g if row.return_date in rets]
        cells = [
            GridCell(departure_date=row.departure_date, return_date=row.return_date,
                     price=None if row.price_cents is None else row.price_cents / 100, currency=row.currency)
            for row in rows if row.departure_date in deps
        ]
        priced = [c for c in cells if c.price is not None]
        return FareGrid(
            departure_dates=deps, return_dates=rets, cells=cells,
            cheapest=min(priced, key=lambda c: c.price) if priced else None, requests=counter[0],
        )

    async def regular_fares(self, req: SearchRequest) -> QuickFares:
        """Just the regular fares, as fast as possible. Same requests (and cache) as the full search,
        so asking for these first costs nothing extra."""
        origin = self.waypoints.get_airport(req.origin)
        dest = self.waypoints.get_airport(req.destination)
        CHECKED_BAGS.set(req.passengers if req.checked_bag else 0)
        s = self.settings

        def one_way(a: Airport, b: Airport, on: date):
            return self._bounded(self.flights.search(a.iata, b.iata, on, req.passengers,
                                                     max_connections=s.baseline_max_connections),
                                 s.baseline_deadline_seconds, [])

        tasks = [one_way(origin, dest, req.departure_date)]
        if req.return_date:
            tasks.append(one_way(dest, origin, req.return_date))
            tasks.append(self._bounded(self.flights.search_round_trip(
                origin.iata, dest.iata, req.departure_date, req.return_date, req.passengers,
                max_connections=s.baseline_max_connections), s.baseline_deadline_seconds, []))
        found = await asyncio.gather(*tasks)
        return QuickFares(
            outbound=found[0][0] if found[0] else None,
            inbound=found[1][0] if len(found) > 1 and found[1] else None,
            round_trip=found[2][0] if len(found) > 2 and found[2] else None,
        )

    async def _direction(self, origin: Airport, dest: Airport, on: date, req: SearchRequest) -> DirectionResult:
        s = self.settings
        counter = [0]
        REQUEST_COUNTER.set(counter)
        loop = asyncio.get_running_loop()

        # ---- Round 1: the regular fare and first tickets to every shortlisted airport, together.
        # The shortlist doesn't wait for the regular fare (it only uses it to prune), which saves
        # a whole round of waiting on the price source.
        baseline_task = asyncio.ensure_future(self._bounded(
            self.flights.search(origin.iata, dest.iata, on, req.passengers, max_connections=s.baseline_max_connections),
            s.baseline_deadline_seconds, [],
        ))
        # Two-wave search: wave 1 prices the strongest guesses; wave 2 is chosen after (see below).
        wave1_slots = s.wave1_hubs if s.two_wave and s.wave1_hubs < s.pass2_hubs else None
        candidates: List[Candidate] = await loop.run_in_executor(
            None, self.planner.plan, origin, dest, on, None, wave1_slots
        )

        def leg(a: str, b: str, d: date, deadline: float = s.round_deadline_seconds):
            return self._bounded(self.flights.search(a, b, d, req.passengers, max_connections=s.leg_max_connections),
                                 deadline, [])

        # Nearby airports (opt-in): first tickets from the other airports in the origin's area to
        # the top split points, and regular tickets from / to the other airports.
        alt_from, alt_to = self._nearby(origin, req), self._nearby(dest, req)
        near_hubs = candidates[: s.nearby_hubs] if alt_from else []
        leg1_task = asyncio.gather(*(leg(origin.iata, c.waypoint.airport.iata, on) for c in candidates))
        alt_leg1_task = asyncio.gather(*(leg(a.iata, c.waypoint.airport.iata, on) for c in near_hubs for a in alt_from))
        nearby_regular_task = asyncio.gather(*(
            self._bounded(self.flights.search(a.iata, b.iata, on, req.passengers,
                                              max_connections=s.baseline_max_connections),
                          s.baseline_deadline_seconds, [])
            for a, b in [(a, dest) for a in alt_from] + [(origin, b) for b in alt_to]
        ))
        baseline_offers, leg1_lists, alt_leg1, nearby_regular = await asyncio.gather(
            baseline_task, leg1_task, alt_leg1_task, nearby_regular_task)
        leg1_lists = list(leg1_lists)
        for i, c in enumerate(near_hubs):
            for j in range(len(alt_from)):
                leg1_lists[i] = leg1_lists[i] + alt_leg1[i * len(alt_from) + j]
        baseline = baseline_offers[0] if baseline_offers else None
        result = DirectionResult(
            origin=arbitrage.airport_out(origin),
            destination=arbitrage.airport_out(dest),
            date=on,
            distance_km=round(geo.haversine_km(origin.point, dest.point), 1),
            baseline=baseline,
            baseline_links=links.search_links(baseline, on) if baseline else [],
            alternatives=self._alternatives(baseline_offers) + self._nearby_regular(nearby_regular, baseline),
            waypoints_considered=[],
            combinations_evaluated=0,
            itineraries=[],
        )
        if baseline is None:
            result.waypoints_considered = [self._wp_out(c, priced=False) for c in candidates]
            result.provider_requests = counter[0]
            return result  # nothing to beat

        ends = self._area(origin) | self._area(dest)
        for a in alt_from + alt_to:
            ends = ends | self._area(a)
        leg1_lists = [self.drop_backtracks(leg1, ends) for leg1 in leg1_lists]
        survivors: List[Tuple[int, Candidate, List[FlightOffer]]] = []
        for c, leg1 in zip(candidates, leg1_lists):
            prices = [p for p in (self._in(o.price_cents, o.currency, baseline.currency) for o in leg1) if p is not None]
            if prices and min(prices) < baseline.price_cents:
                survivors.append((min(prices), c, leg1))
        survivors.sort(key=lambda t: t[0])
        nights = self._allowed_nights(req)

        # ---- Pass 2b: second legs, cheapest first leg first, inside the request budget.
        # With two waves, wave 1 may use only part of the budget so wave 2 has room.
        plans = []
        cap = (int(s.max_requests_per_direction * s.wave1_budget_share) if wave1_slots
               else s.max_requests_per_direction)
        budget = cap - counter[0]
        for rank, (_, c, leg1) in enumerate(survivors):
            days = self._leg2_days(c.waypoint.airport, leg1, nights)
            # The cheapest few split points also get second tickets into the nearby airports.
            to = [dest.iata] + ([b.iata for b in alt_to] if rank < s.nearby_hubs else [])
            if len(days) > budget:
                continue
            if len(days) * len(to) > budget:
                to = [dest.iata]
            budget -= len(days) * len(to)
            plans.append((c, leg1, days, to))
        priced = {c.waypoint.airport.iata for c, _, _, _ in plans}
        per_hub = await asyncio.gather(
            *(self._splice_via(origin, c.waypoint.airport, dest, leg1, days, req, baseline, nights, to,
                               c.selected_by)
              for c, leg1, days, to in plans)
        )

        itineraries: List[Itinerary] = []
        for evaluated, found in per_hub:
            result.combinations_evaluated += evaluated
            itineraries.extend(found)

        # ---- Wave 2: choose the next cities from what wave 1 showed, then price them.
        if wave1_slots:
            more, wave2, priced2, evaluated2 = await self._wave2(
                origin, dest, on, req, baseline, nights, candidates, survivors, priced, itineraries, ends, leg, counter)
            itineraries.extend(more)
            result.combinations_evaluated += evaluated2
            candidates = candidates + wave2
            priced |= priced2

        if self.visa is not None:
            for it in itineraries:
                it.visa = self.visa.check(req.nationality, it.waypoint.country)
            if req.nationality and s.hide_visa_blocked:
                kept = [i for i in itineraries if i.visa.status != VisaStatus.blocked]
                result.hidden_by_visa = len(itineraries) - len(kept)
                itineraries = kept

        for it in itineraries:
            try:
                it.convenience = self._convenience(it, baseline, req)
                it.value = valuation.breakdown(
                    it, baseline.duration_minutes if baseline else None, req.passengers,
                    lambda usd, cur=it.currency: (self._in(int(round(usd * 100)), "USD", cur) or usd * 100) / 100,
                    s.value_hour_usd, s.value_hassle_usd, s.value_rescue_share)
            except Exception:
                pass    # display scores; never fail a search over them

        result.itineraries = arbitrage.rank(itineraries, s.max_itineraries_per_waypoint, s.max_results)
        result.stop_options = arbitrage.stop_options(result.itineraries)
        result.waypoints_considered = [self._wp_out(c, c.waypoint.airport.iata in priced) for c in candidates]
        if self.wins is not None:
            best: dict = {}
            for it in itineraries:      # every splice cheaper than the regular fare, before display limits
                best[it.waypoint.iata] = max(best.get(it.waypoint.iata, 0.0), it.savings_pct)
            try:
                self.wins.record(origin.iata, dest.iata, on.month, priced, best)
            except Exception:
                pass    # memory is best-effort; never fail a search over it
        result.provider_requests = counter[0]
        return result

    # ------------------------------------------------------------------ return trips

    async def _round_trip(self, origin: Airport, dest: Airport, req: SearchRequest) -> Tuple[List[TripFare], int]:
        """The regular round-trip ticket: one paid search, the real price to beat."""
        counter = [0]
        REQUEST_COUNTER.set(counter)
        fares = await self._bounded(self.flights.search_round_trip(
            origin.iata, dest.iata, req.departure_date, req.return_date, req.passengers,
            max_connections=self.settings.baseline_max_connections,
        ), self.settings.baseline_deadline_seconds, [])
        return fares, counter[0]

    async def _round_trip_split_fares(self, origin: Airport, dest: Airport, req: SearchRequest):
        """Ticket A (home <-> hub) and ticket B (hub <-> destination) fares per gateway hub.

        About 3-5 paid searches per hub: one for ticket A, then ticket B on the date
        pairs that fit inside it. A hub with no flights to the destination costs two.
        """
        s = self.settings
        counter = [0]
        REQUEST_COUNTER.set(counter)
        ends = self._area(origin) | self._area(dest)
        hubs = roundtrip.gateway_hubs(origin, dest, self.waypoints.all_airports(), s)

        async def per_hub(hub: Airport):
            a = await self._bounded(
                self.flights.search_round_trip(origin.iata, hub.iata, req.departure_date, req.return_date,
                                               req.passengers, max_connections=s.baseline_max_connections),
                s.round_deadline_seconds, [])
            a = [f for f in a if roundtrip.avoids(f, ends)]
            # The cheapest ticket A fares, plus the fastest few so quick trips aren't cut on price.
            fastest = sorted(a, key=lambda f: (f.outbound.duration_minutes + f.inbound.duration_minutes, f.price_cents))
            a = list({f.id: f for f in a[: s.rt_split_fares] + fastest[:5]}.values())
            if not a:
                return hub, [], []
            # Ticket B dates must fit inside ticket A: cover the cheapest and the fastest A.
            pairs = list(dict.fromkeys(roundtrip.ticket_b_dates(a[0], hub, req.return_date)
                                       + roundtrip.ticket_b_dates(fastest[0], hub, req.return_date)))
            if not pairs:
                return hub, a, []

            async def b_on(out: date, back: date):
                return await self._bounded(
                    self.flights.search_round_trip(hub.iata, dest.iata, out, back, req.passengers,
                                                   max_connections=s.leg_max_connections),
                    s.round_deadline_seconds, [])
            first = await b_on(*pairs[0])       # probe: no fares at all means no route, stop there
            rest = await asyncio.gather(*(b_on(*p) for p in pairs[1:])) if first else []
            b = [f for f in first + [x for r in rest for x in r] if roundtrip.avoids(f, ends)]
            return hub, a, b

        found = await asyncio.gather(*(per_hub(h) for h in hubs))
        return found, counter[0]

    async def _round_trip_splits(self, origin: Airport, dest: Airport, req: SearchRequest, fares,
                                 trip: TripSummary) -> List[RoundTripSplice]:
        """Keep round-trip splits that beat the whole-trip fare, and update the verdict."""
        s = self.settings
        if trip.baseline is None:
            return []
        cur = trip.currency
        baseline = int(round(trip.baseline * 100))
        min_after = self._min_after(baseline, origin, dest, cur)
        gate = pricing.active(s)
        matches = []
        fees = {}
        for hub, a, b in fares:
            for m in roundtrip.match(origin, hub, dest, a, b, s):
                pa, pb = self._in(m.a.price_cents, m.a.currency, cur), self._in(m.b.price_cents, m.b.currency, cur)
                if pa is None or pb is None:
                    continue
                total = pa + pb
                fee = self._split_fee(total, baseline - total, 2, cur)
                if baseline - total <= 0 or (gate and baseline - total - fee <= min_after):
                    continue
                fees[id(m)] = fee
                matches.append((total, m))
        # Keep the cheapest combinations and the fastest ones, then build and rank them.
        def trip_min(m):
            out = (m.b.outbound.arrives_at - m.a.outbound.departs_at).total_seconds()
            back = (m.a.inbound.arrives_at - m.b.inbound.departs_at).total_seconds()
            return (out + back) / 60
        cap = 6 * s.rt_split_results
        cheap = sorted(matches, key=lambda t: t[0])[:cap]
        quick = sorted(matches, key=lambda t: (trip_min(t[1]), t[0]))[: 2 * s.rt_split_results]
        value = sorted(matches, key=lambda t: t[0] + 2000 * trip_min(t[1]) / 60)[: 2 * s.rt_split_results]
        matches = list({id(t[1]): t for t in cheap + quick + value}.values())
        matches.sort(key=lambda t: t[0])
        flights = {f.id: f for _, m in matches for f in (m.a.outbound, m.b.inbound)}
        hist = await asyncio.gather(*(self.on_time.history(f) for f in flights.values()))
        otp = dict(zip(flights.keys(), hist))
        by_total = {}
        built = [
            roundtrip.build(
                m, origin, dest, total, baseline, trip.baseline_kind or "round_trip", cur, req.return_date,
                trip.round_trip,
                risk.assess(m.out_layover, m.mct, *otp[m.a.outbound.id]),
                risk.assess(m.back_layover, m.mct, *otp[m.b.inbound.id]),
            )
            for total, m in matches
        ]
        for (total, m), split in zip(matches, built):
            by_total[split.id] = fees[id(m)]
        splits = roundtrip.rank(built, per_hub=3, limit=s.rt_split_results)
        if splits:
            best = splits[0]
            fee = by_total.get(best.id, 0)
            trip.best_round_trip_split = best.total
            current = None if trip.best_total is None else trip.best_total + trip.fees
            if current is None or best.total + fee / 100 < current:
                trip.verdict = "round_trip_split"
                trip.savings = best.savings
                trip.fees = fee / 100
                trip.best_total = best.total
                regular = "the regular round-trip ticket" if trip.baseline_kind == "round_trip" else "two regular one-way tickets"
                trip.message = (f"Two round-trip tickets through {best.hub.city} save {cur} {best.savings:,.2f} "
                                f"against {regular} at {cur} {trip.baseline:,.2f}.")
        return splits

    def _whole_trip(
        self, out: DirectionResult, back: DirectionResult, round_trips: List[TripFare], req: SearchRequest
    ) -> TripSummary:
        """Judge splits against the whole trip, not one direction.

        The fare to beat is the cheaper of the regular round-trip ticket and two
        regular one-ways. A split in one direction only counts if, paired with the
        cheapest way to fly the other direction, the whole trip costs less. Splits
        that fail that test are removed, and the rest are re-scored as whole-trip
        savings.
        """
        s = self.settings
        cur = (out.baseline or back.baseline or (round_trips[0] if round_trips else None))
        cur = cur.currency if cur else "USD"

        def c(cents: int, currency: str) -> Optional[int]:
            return self._in(cents, currency, cur)

        def best_split(r: DirectionResult) -> Optional[Tuple[int, int]]:
            """(ticket price, Splicer fee) of the split that is cheapest once its fee is paid."""
            vals = []
            for i in r.itineraries:
                price = c(int(round(i.spliced_price * 100)), i.currency)
                fee_i = c(int(round(i.service_fee * 100)), i.currency) or 0
                if price is not None:
                    vals.append((price + fee_i, price, fee_i))
            return min(vals)[1:] if vals else None

        split_out_before, split_back_before = best_split(out), best_split(back)   # before trip filtering
        ow_out = c(out.baseline.price_cents, out.baseline.currency) if out.baseline else None
        ow_back = c(back.baseline.price_cents, back.baseline.currency) if back.baseline else None
        ow_total = ow_out + ow_back if ow_out is not None and ow_back is not None else None
        rt = next((v for v in (c(f.price_cents, f.currency) for f in round_trips) if v is not None), None)

        summary = TripSummary(
            currency=cur,
            round_trip=round_trips[0] if round_trips else None,
            one_ways_total=None if ow_total is None else ow_total / 100,
            verdict="no_fares",
            message="No regular fares were found for these dates, so there is nothing to compare against.",
            links=links.round_trip_links(out.origin.iata, out.destination.iata, req.departure_date, req.return_date),
        )
        candidates = [(v, k) for v, k in ((rt, "round_trip"), (ow_total, "one_ways")) if v is not None]
        if not candidates:
            return summary
        baseline, kind = min(candidates)
        summary.baseline, summary.baseline_kind = baseline / 100, kind

        def option(ow: Optional[int], split: Optional[Tuple[int, int]]) -> Tuple[Optional[int], Optional[str], int]:
            """Cheapest way to fly one direction: (ticket price, kind, Splicer fee). A split
            only wins if it is still cheaper once its fee is paid."""
            opts = []
            if ow is not None:
                opts.append((ow, ow, "one_way", 0))
            if split is not None:
                price, paid = split
                opts.append((price + paid, price, "split", paid))
            if not opts:
                return None, None, 0
            _, price, kind, paid = min(opts)
            return price, kind, paid

        min_after = self._min_after(baseline, out.origin, out.destination, cur)
        gate = pricing.active(s)
        hidden = 0
        best_other = {
            id(out): option(ow_back, best_split(back)),
            id(back): option(ow_out, best_split(out)),
        }
        for r in (out, back):
            other, other_kind, other_fee = best_other[id(r)]
            kept = []
            for it in r.itineraries:
                mine = c(int(round(it.spliced_price * 100)), it.currency)
                if other is None or mine is None:
                    hidden += 1
                    continue
                total = mine + other
                saving = baseline - total
                fee = self._split_fee(mine, saving, 2, cur)
                after_fee = saving - fee - other_fee
                if saving <= 0 or (gate and after_fee <= min_after):
                    hidden += 1
                    continue
                it.trip = TripContext(baseline=baseline / 100, baseline_kind=kind, other_direction=other / 100,
                                      other_kind=other_kind, other_fee=other_fee / 100, total=total / 100)
                it.direct_price = baseline / 100
                it.net_savings = saving / 100
                it.savings_pct = round(100 * saving / baseline, 1)
                it.savings_after_fee = after_fee / 100
                it.service_fee = fee / 100
                it.currency = cur
                kept.append(it)
            r.itineraries = arbitrage.rank(kept, s.max_itineraries_per_waypoint, s.max_results)
            r.stop_options = arbitrage.stop_options(r.itineraries)
        summary.hidden_not_cheaper = hidden

        out_best, out_kind, out_fee = option(ow_out, best_split(out))
        back_best, back_kind, back_fee = option(ow_back, best_split(back))
        if out_best is None or back_best is None:
            summary.message = "One direction has no fares on these dates."
            return summary
        best_total = out_best + back_best
        fees = out_fee + back_fee
        summary.fee_per_split = (out_fee or back_fee) / 100
        # (tickets, tickets + fee) for the cheapest whole trip that uses a split in either direction.
        with_split = [t for t in (
            None if split_out_before is None else (sum(split_out_before[:1]) + back_best,
                                                   sum(split_out_before) + back_best),
            None if split_back_before is None else (out_best + split_back_before[0],
                                                    out_best + sum(split_back_before)),
        ) if t is not None]
        if with_split:
            summary.best_split_total = min(t[0] for t in with_split) / 100
        summary.best_total, summary.best_outbound, summary.best_inbound = best_total / 100, out_kind, back_kind
        summary.savings, summary.fees = (baseline - best_total) / 100, fees / 100

        money = lambda cents: f"{cur} {cents / 100:,.2f}"  # noqa: E731
        regular = "the regular round-trip ticket" if kind == "round_trip" else "two regular one-way tickets"
        if "split" in (out_kind, back_kind) and baseline - best_total - fees > (min_after if gate else 0):
            summary.verdict = "split"
            summary.message = (f"Splitting saves {money(baseline - best_total)} on the whole trip "
                               f"against {regular} at {money(baseline)}.")
        else:
            summary.verdict = kind
            summary.message = f"Book {regular}: {money(baseline)}. No split makes the whole trip cheaper."
            if with_split:
                worst = min(t[1] for t in with_split) - baseline
                if worst > 0:
                    summary.message = (f"Book {regular}: {money(baseline)}. The cheapest trip using a split "
                                       f"would cost {money(worst)} more, including our fee.")
        return summary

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
        req: SearchRequest, baseline: FlightOffer, nights: List[int], to: Optional[List[str]] = None,
        selected_by: str = "",
    ) -> Tuple[int, List[Itinerary]]:
        s = self.settings
        to = to or [dest.iata]
        leg2_by_day = await asyncio.gather(
            *(self._bounded(self.flights.search(hub.iata, b, d, req.passengers,
                                                max_connections=s.leg_max_connections), s.round_deadline_seconds, [])
              for d in days for b in to)
        )
        ends = self._area(origin) | self._area(dest)
        for b in to:
            try:
                ends = ends | self._area(self.waypoints.get_airport(b))
            except KeyError:
                pass
        for o in {l.origin for l in leg1}:
            try:
                ends = ends | self._area(self.waypoints.get_airport(o))
            except KeyError:
                pass
        leg2 = self.drop_backtracks([o for day in leg2_by_day for o in day], ends)
        if not leg2:
            return 0, []

        mct = self_transfer_mct(origin, hub, dest, s)
        connections: List[Connection] = match_connections(
            leg1, leg2, mct, s, same_currency_only=self.fx is None, hub_tz=hub.tz, allowed_nights=nights,
            international=origin.country != hub.country or dest.country != hub.country
        )

        def total(c: Connection) -> Optional[int]:
            a = self._in(c.leg1.price_cents, c.leg1.currency, baseline.currency)
            b = self._in(c.leg2.price_cents, c.leg2.currency, baseline.currency)
            return None if a is None or b is None else a + b

        # Price first, then fetch delay history only for flights that survive.
        profitable = [c for c in connections if (t := total(c)) is not None and t < baseline.price_cents]
        flights = {}
        for c in profitable:
            flights[c.leg1.id] = c.leg1
            flights[c.leg2.id] = c.leg2
        hist = await asyncio.gather(*(self.on_time.history(o) for o in flights.values()))
        otp = dict(zip(flights.keys(), hist))

        min_after = self._min_after(baseline.price_cents, origin, dest, baseline.currency)
        found: List[Itinerary] = []
        for c in profitable:
            assessment = await self._assess(c, origin, hub, dest, req, otp, leg2)
            spliced = total(c)
            fee = self._split_fee(spliced, baseline.price_cents - spliced, 2, baseline.currency)
            quote = self.insurance.quote_cents(spliced, assessment.score)
            it = arbitrage.build_itinerary(c, hub, baseline, assessment, quote, self.fx, fee,
                                           min_after if pricing.active(s) else 0)
            if it:
                it.notices = self._notices(it, hub)
                it.tricks = self._tricks(it, origin, dest, hub, selected_by)
                found.append(it)
        return len(leg1) * len(leg2), found

    def _tricks(self, it: Itinerary, origin: Airport, dest: Airport, hub: Airport, selected_by: str) -> List[str]:
        """How this split gets its price, in words, for the result's tags."""
        out = []
        l1, l2 = it.legs[0], it.legs[-1]
        if l1.origin != origin.iata:
            out.append(f"Leaves from {self._short(l1.origin)}")
        if l2.destination != dest.iata:
            out.append(f"Lands at {self._short(l2.destination)}")
        if selected_by == "gateway":
            out.append(f"Positioning flight to {hub.city} ({hub.iata})")
        return out

    def _nearby_regular(self, found: List[List[FlightOffer]], baseline: Optional[FlightOffer]) -> List[RegularOption]:
        """Regular single tickets from / to a nearby airport that beat the main airports' fare."""
        out = []
        for offers in found:
            if not offers:
                continue
            f = offers[0]
            if baseline is not None:
                p = self._in(f.price_cents, f.currency, baseline.currency)
                if p is None or p >= baseline.price_cents:
                    continue
            where = (f"From {self._short(f.origin)}" if baseline is None or f.origin != baseline.origin
                     else f"Into {self._short(f.destination)}")
            out.append(RegularOption(tag=where, flight=f))
        return sorted(out, key=lambda o: o.flight.price_cents)

    def _group(self, ap: Airport, origin: Airport, dest: Airport) -> str:
        """Which family a connection city belongs to, for two-wave search."""
        if ap.country == origin.country:
            return "origin_country"
        if ap.country == dest.country:
            return "dest_country"
        return regions.region_of(ap.country) or "other"

    async def _wave2(self, origin, dest, on, req, baseline, nights, wave1, survivors, priced, found, ends, leg,
                     counter):
        """Pick and price wave 2 using wave 1's results.

        Each wave-1 city is a signal for its family (same region, or the origin's or destination's
        own country): a family that produced splices scores its best saving %, one that only got
        cheap first tickets scores 0, one where every first ticket was too dear (or absent) scores
        -10. Families not tried yet score 1, so they still beat known losers. Wave 2 takes the best
        families first, keeping the planner's order inside each family.
        """
        s = self.settings
        remaining = s.max_requests_per_direction - counter[0]
        n = min(s.pass2_hubs - s.wave1_hubs, remaining // 3)
        if n <= 0:
            return [], [], set(), 0
        loop = asyncio.get_running_loop()
        pool = await loop.run_in_executor(None, self.planner.plan, origin, dest, on, None,
                                          s.pass2_hubs + s.wave2_pool)
        seen = {c.waypoint.airport.iata for c in wave1}
        pool = [c for c in pool if c.waypoint.airport.iata not in seen and c.selected_by != "gateway"]
        if not pool:
            return [], [], set(), 0

        best = {}
        for it in found:
            best[it.waypoint.iata] = max(best.get(it.waypoint.iata, 0.0), it.savings_pct)
        survived = {c.waypoint.airport.iata for _, c, _ in survivors}
        family: dict = {}
        for c in wave1:
            iata = c.waypoint.airport.iata
            g = self._group(c.waypoint.airport, origin, dest)
            score = best[iata] if iata in best else 0.0 if iata in survived else -10.0
            family[g] = max(family.get(g, -10.0), score)
        ranked = sorted(enumerate(pool), key=lambda t: (
            -family.get(self._group(t[1].waypoint.airport, origin, dest), 1.0), t[0]))
        wave2 = [c for _, c in ranked[:n]]

        leg1_lists = await asyncio.gather(*(leg(origin.iata, c.waypoint.airport.iata, on) for c in wave2))
        surv = []
        for c, leg1 in zip(wave2, leg1_lists):
            leg1 = self.drop_backtracks(leg1, ends)
            prices = [p for p in (self._in(o.price_cents, o.currency, baseline.currency) for o in leg1) if p is not None]
            if prices and min(prices) < baseline.price_cents:
                surv.append((min(prices), c, leg1))
        surv.sort(key=lambda t: t[0])
        plans, budget = [], s.max_requests_per_direction - counter[0]
        for _, c, leg1 in surv:
            days = self._leg2_days(c.waypoint.airport, leg1, nights)
            if len(days) > budget:
                continue
            budget -= len(days)
            plans.append((c, leg1, days))
        per_hub = await asyncio.gather(*(
            self._splice_via(origin, c.waypoint.airport, dest, leg1, days, req, baseline, nights, [dest.iata],
                             c.selected_by)
            for c, leg1, days in plans))
        out, evaluated = [], 0
        for e, f in per_hub:
            evaluated += e
            out.extend(f)
        return out, wave2, {c.waypoint.airport.iata for c, _, _ in plans}, evaluated

    def _country(self, iata: str) -> Optional[str]:
        try:
            return self.waypoints.get_airport(iata).country
        except KeyError:
            return None

    async def _condition(self, hub: Airport, on: date) -> Optional[str]:
        key = (hub.iata, on, date.today())      # forecasts change: re-ask each day
        if len(self._forecasts) > 5000:
            self._forecasts.clear()
        if key not in self._forecasts:
            try:
                self._forecasts[key] = await self.forecast.condition(hub, on)
            except Exception:
                self._forecasts[key] = None
        return self._forecasts[key]

    @staticmethod
    def _recovery(c: Connection, leg2: List[FlightOffer]) -> Tuple[int, Optional[float]]:
        """Later ticket-2 flights within 24 h, and hours to the next one we saw (if any)."""
        later = {(o.flight_number, o.departs_at) for o in leg2 if o.departs_at > c.leg2.departs_at}
        within = [d for _, d in later if d <= c.leg2.departs_at + timedelta(hours=24)]
        nxt = min((d for _, d in later), default=None)
        hours = None if nxt is None else (nxt - c.leg2.departs_at).total_seconds() / 3600
        return len(within), hours

    async def _assess(self, c: Connection, origin: Airport, hub: Airport, dest: Airport, req: SearchRequest,
                      otp: dict, leg2: List[FlightOffer]):
        """Whole-trip risk for one splice: both tickets, the transfer, the connection day's weather."""
        recovery, hours = self._recovery(c, leg2)
        return await assess_splice(
            c.leg1, c.leg2, hub, dest, c.layover_minutes, c.mct_minutes, c.stop_nights > 0,
            req.checked_bag, req.nationality, otp[c.leg1.id], otp[c.leg2.id],
            self.transfers, self.weather, self._condition, self._country, recovery, hours,
        )

    def _usd_to(self, currency: str):
        return lambda cents: (self._in(cents, "USD", currency) or cents) if cents else 0

    def _split_fee(self, tickets_cents: int, savings_cents: int, tickets: int, currency: str) -> int:
        return pricing.fee_cents(self.settings, tickets_cents, savings_cents, tickets, self._usd_to(currency))

    def _min_after(self, baseline_cents: int, origin, dest, currency: str) -> int:
        domestic = origin.country == dest.country
        return pricing.min_after_fee_cents(self.settings, baseline_cents, domestic, self._usd_to(currency))

    def _convenience(self, it: Itinerary, baseline: Optional[FlightOffer], req: SearchRequest):
        l1, l2 = it.legs[0], it.legs[-1]
        hub_country = it.waypoint.country
        arrival_from = self._country(l1.via[-1] if l1.via else l1.origin)
        return convenience.score(it, baseline, it.waypoint.city, req.checked_bag,
                                 passport_control=arrival_from is not None and arrival_from != hub_country)

    @staticmethod
    def _notices(it: Itinerary, hub: Airport) -> List[str]:
        l1, l2 = it.legs
        out = [f"Two separate tickets: collect your bags in {hub.city} and check in again for ticket 2"]
        if l1.bag_pricing is None and l1.checked_bags and l2.checked_bags == 0:
            out.append("Ticket 2 includes no checked bag; add one when booking")
        for n, leg in ((1, l1), (2, l2)):
            if leg.bag_pricing == "unknown":
                out.append(f"Ticket {n}: the checked-bag fee isn't known yet and isn't in the price; check when booking")
            elif leg.bag_pricing == "estimated":
                out.append(f"Ticket {n}: price includes an estimated checked-bag fee")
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


async def assess_splice(l1: FlightOffer, l2: FlightOffer, hub: Airport, dest: Airport, layover: int, mct: int,
                        next_day: bool, checked_bag: bool, nationality: Optional[str], hist1, hist2,
                        transfers, weather, condition, country, recovery=None, hours=None):
    """Shared by search and checkout, so the protection price charged matches the one shown.

    hist1 / hist2: (on-time rate, delay stats or None) for each ticket.
    condition(hub, date): awaitable forecast condition; country(iata): country code or None.
    """
    arrival_from = l1.via[-1] if l1.via else l1.origin
    departure_to = l2.via[0] if l2.via else l2.destination
    est = transfer.estimate(transfers, l1, l2, hub, country(arrival_from), country(departure_to),
                            checked_bag, nationality)
    on = l1.arrives_at.astimezone(ZoneInfo(hub.tz)).date()
    day = weather.day(hub, on, await condition(hub, on))
    return risk.assess_chain(
        layover, mct, est, *hist1, *hist2, day=day, recovery_options=recovery, hours_to_next=hours,
        next_day=next_day, destination_city=dest.city,
    )
