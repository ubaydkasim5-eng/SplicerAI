"""Tests for the strategy features: fare memory, Pass 1 planner, pruning, request
budget, FX, service fee, visa screen, telemetry and the unlock flow."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.data.airports import AIRPORTS, load_world_airports
from app.engine import SplicerEngine
from app.fx import FxRates
from app.main import app
from app.models import FlightOffer, SearchRequest, VisaStatus
from app.planner import Pass1Planner
from app.providers.flights import FlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider
from app.store import DUFFEL_FREE_RATIO, FareMemory, LocalStore, RouteMap, Telemetry
from app.visa import VisaChecker
from app.waypoints import InMemoryWaypointRepository

DAY = date.today() + timedelta(days=40)
S = Settings(pass2_hubs=6, exploration_hubs=2)


class FakeProvider(FlightProvider):
    """Programmable fares: prices[(o, d)] = (cents, currency). One flight per day at 10:00 local."""

    name = "fake"

    def __init__(self, prices, duration=300, **kw):
        super().__init__(**kw)
        self.prices = prices
        self.duration = duration
        self.calls = []

    async def _search(self, origin, destination, on, passengers, max_connections):
        self.calls.append((origin, destination, on))
        if (origin, destination) not in self.prices:
            return []
        cents, cur = self.prices[(origin, destination)]
        a = AIRPORTS[origin]
        dep = datetime(on.year, on.month, on.day, 10, tzinfo=ZoneInfo(a.tz)).astimezone(timezone.utc)
        arr = dep + timedelta(minutes=self.duration)
        o = FlightOffer(id=f"f_{origin}{destination}{on}", origin=origin, destination=destination,
                        carrier_code="XF", carrier_name="Fake", flight_number="XF1", departs_at=dep,
                        arrives_at=arr, departs_local=dep.isoformat()[:16], arrives_local=arr.isoformat()[:16],
                        duration_minutes=self.duration, price_cents=cents * passengers, currency=cur,
                        source="fake", checked_bags=1)
        self.offers.put(o)
        return [o]


def routes_for(prices):
    rm = RouteMap(LocalStore(":memory:"))
    rm.upsert([(o, d, "XF", 7, "test") for (o, d) in prices])
    return rm


def engine_with(prices, settings=S, memory=None, fx=None, visa=None, telemetry=None, routes="auto"):
    if routes == "auto":
        routes = routes_for(prices)
    flights = FakeProvider(prices)
    repo = InMemoryWaypointRepository(settings, graph=routes)
    eng = SplicerEngine(settings, repo, flights, MockOnTimeProvider(), MockInsuranceProvider(),
                        fare_memory=memory, route_map=routes, fx=fx, visa=visa, telemetry=telemetry)
    return eng, flights


# ---------------------------------------------------------------- fare memory + planner

def test_fare_memory_records_and_answers_both_ends():
    store = LocalStore(":memory:")
    mem = FareMemory(store, FxRates())
    eng, flights = engine_with({("IAH", "DXB"): (40000, "USD"), ("DXB", "BOM"): (15000, "USD"),
                                ("IAH", "BOM"): (120000, "USD")}, memory=mem, fx=FxRates())
    flights.observer = mem.record
    asyncio.run(eng.search(SearchRequest(origin="IAH", destination="BOM", departure_date=DAY)))
    assert mem.size() >= 3
    assert mem.from_origin("IAH", DAY)["DXB"] == 40000
    assert "DXB" in mem.into_dest("BOM", DAY + timedelta(days=1))


def test_planner_puts_remembered_winners_first_and_keeps_exploration_slots():
    store = LocalStore(":memory:")
    mem = FareMemory(store, FxRates())
    def obs(o, d, cents):
        mem.record([FlightOffer(id=f"{o}{d}", origin=o, destination=d, carrier_code="X", carrier_name="X",
                                flight_number="X1", departs_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
                                arrives_at=datetime(2030, 1, 1, 5, tzinfo=timezone.utc), departs_local="",
                                arrives_local="", duration_minutes=300, price_cents=cents)], DAY, 1)
    # Cheap remembered splice via IST, expensive one via LHR, and many corridor airports.
    obs("JFK", "IST", 30000); obs("IST", "DEL", 20000)
    obs("JFK", "LHR", 60000); obs("LHR", "DEL", 70000)
    planner = Pass1Planner(S, InMemoryWaypointRepository(S), mem, None)
    plan = planner.plan(AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, baseline_usd_pp=100000)
    assert plan[0].waypoint.airport.iata == "IST" and plan[0].selected_by == "fare_memory"
    assert "LHR" not in [c.waypoint.airport.iata for c in plan]       # memory says it can't win
    assert len(plan) == S.pass2_hubs
    assert sum(c.selected_by == "exploration" for c in plan) >= S.exploration_hubs
    # Route-map airports are tried even with no price history ("add airports with no history yet").
    rm = RouteMap(LocalStore(":memory:"))
    rm.upsert([("JFK", "CMN", "AT", 7, "t"), ("CMN", "DEL", "AT", 3, "t")])
    plan = Pass1Planner(S, InMemoryWaypointRepository(S), None, rm).plan(AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, None)
    assert plan[0].waypoint.airport.iata == "CMN" and plan[0].selected_by == "route_map"


def test_route_map_unknown_vs_zero_and_neighbours():
    store = LocalStore(":memory:")
    rm = RouteMap(store)
    jfk, dxb, bom = AIRPORTS["JFK"], AIRPORTS["DXB"], AIRPORTS["BOM"]
    assert rm.weekly_frequency(jfk, dxb) is None                       # nothing known yet
    rm.upsert([("JFK", "DXB", "EK", 21, "test"), ("DXB", "BOM", "EK", 28, "test")])
    assert rm.weekly_frequency(jfk, dxb) == 21
    assert rm.weekly_frequency(jfk, bom) == 0                         # JFK known, edge absent
    assert set(rm.destinations_from("JFK")) & set(rm.origins_into("BOM")) == {"DXB"}


# ---------------------------------------------------------------- pass 2

def test_pass2_prunes_hubs_whose_first_leg_cannot_win():
    prices = {("JFK", "DEL"): (100000, "USD")}
    for h in ("LHR", "IST", "DXB", "FRA", "DOH", "AMS"):
        prices[("JFK", h)] = (120000, "USD") if h != "IST" else (30000, "USD")
        prices[(h, "DEL")] = (20000, "USD")
    eng, flights = engine_with(prices)
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    leg2_hubs = {o for (o, d, _) in flights.calls if d == "DEL" and o != "JFK"}
    assert leg2_hubs == {"IST"}                                       # only the cheap first leg survives
    assert all(i.waypoint.iata == "IST" for i in res.outbound.itineraries)
    assert res.outbound.itineraries
    priced = [w for w in res.outbound.waypoints_considered if w.priced]
    assert [w.airport.iata for w in priced] == ["IST"]


def test_request_budget_is_never_exceeded():
    prices = {("JFK", "DEL"): (100000, "USD")}
    for h in AIRPORTS:
        if h not in ("JFK", "DEL"):
            prices[("JFK", h)] = (10000, "USD")
            prices[(h, "DEL")] = (10000, "USD")
    s = replace(S, pass2_hubs=10, max_requests_per_direction=20)
    eng, flights = engine_with(prices, settings=s, routes=None)
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    assert res.outbound.provider_requests <= 20
    assert len(flights.calls) <= 20


def test_fx_converts_instead_of_dropping():
    prices = {("JFK", "DEL"): (100000, "USD"), ("JFK", "IST"): (25000, "EUR"), ("IST", "DEL"): (1500000, "INR")}
    fx = FxRates({"USD": 1.0, "EUR": 0.5, "INR": 100.0})
    eng, _ = engine_with(prices, fx=fx)
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    it = next(i for i in res.outbound.itineraries if i.waypoint.iata == "IST")
    assert it.fx_converted and it.currency == "USD"
    assert it.spliced_price == pytest.approx(500 + 150)               # 250 EUR + 15000 INR in USD
    # Without an FX table the mixed-currency splice is skipped, as before.
    eng2, _ = engine_with(prices)
    res2 = asyncio.run(eng2.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    assert not res2.outbound.itineraries


def test_service_fee_hides_splices_it_would_wipe_out():
    prices = {("JFK", "DEL"): (100000, "USD"), ("JFK", "IST"): (60000, "USD"), ("IST", "DEL"): (37000, "USD")}
    eng, _ = engine_with(prices)                                       # saves $30
    assert asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY))).outbound.itineraries
    eng, _ = engine_with(prices, settings=replace(S, service_fee_usd=49))
    assert not asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY))).outbound.itineraries
    prices[("IST", "DEL")] = (20000, "USD")                            # saves $200
    eng, _ = engine_with(prices, settings=replace(S, service_fee_usd=49))
    its = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY))).outbound.itineraries
    assert its and all(i.service_fee == 49 and i.savings_after_fee == pytest.approx(i.net_savings - 49) for i in its)
    assert any("collect your bags" in n for n in its[0].notices)


# ---------------------------------------------------------------- visa

def test_visa_checker_categories():
    v = VisaChecker()
    assert v.check(None, "AE").status == VisaStatus.unknown
    assert v.check("US", "US").status == VisaStatus.ok
    assert v.check("US", "GB").status in (VisaStatus.ok, VisaStatus.action)   # visa-free or ETA
    assert v.check("IN", "US").status == VisaStatus.blocked


def test_visa_blocked_splices_are_hidden_with_nationality():
    prices = {("JFK", "DEL"): (100000, "USD"), ("JFK", "LHR"): (30000, "USD"), ("LHR", "DEL"): (20000, "USD")}
    blocked = VisaChecker()
    blocked._rules[("ZZ", "GB")] = "visa required"
    eng, _ = engine_with(prices, visa=blocked)
    base = SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)
    assert asyncio.run(eng.search(base)).outbound.itineraries[0].visa.status == VisaStatus.unknown
    res = asyncio.run(eng.search(base.model_copy(update={"nationality": "ZZ"})))
    assert not res.outbound.itineraries and res.outbound.hidden_by_visa >= 1


# ---------------------------------------------------------------- telemetry + HTTP

def test_telemetry_unit_economics():
    t = Telemetry(LocalStore(":memory:"))
    for _ in range(10):
        t.search("JFK", "DEL", DAY, "duffel", 400, 20, 3, 31.0)
    t.funnel("unlock", None, 49.0)
    m = t.summary()
    assert m["searches"] == 10 and m["provider_requests_per_search"] == 400
    assert m["searches_per_conversion"] == 10 and m["revenue_usd"] == 49
    assert m["duffel_excess_search_fees_usd_est"] == pytest.approx((4000 - DUFFEL_FREE_RATIO) * 0.005)


def test_world_airports_cover_secondary_cities():
    world = load_world_airports()
    assert len(world) > 3000
    for code in ("CEI", "HYD", "SGN", "DMK", "AMD"):
        assert code in world
    assert world["DXB"].pax_m == AIRPORTS["DXB"].pax_m                # curated seed wins


def test_unlock_and_metrics_endpoints():
    with TestClient(app) as c:
        day = (date.today() + timedelta(days=30)).isoformat()
        data = c.post("/api/search", json={"origin": "SEA", "destination": "MIA", "departure_date": day}).json()
        it = data["outbound"]["itineraries"][0]
        assert it["service_fee"] == 49 and it["savings_after_fee"] > 0
        r = c.post("/api/unlock", json={"leg_offer_ids": [l["id"] for l in it["legs"]],
                                        "payment_method": "pm_mock_ok", "search_id": data["meta"]["search_id"]})
        assert r.status_code == 200 and r.json()["status"] == "unlocked"
        assert r.json()["fee_charged"] == 49
        assert all(len(leg["links"]) >= 2 for leg in r.json()["legs"])
        declined = c.post("/api/unlock", json={"leg_offer_ids": [l["id"] for l in it["legs"]],
                                               "payment_method": "pm_mock_decline"})
        assert declined.json()["status"] == "payment_declined"
        assert c.post("/api/unlock", json={"leg_offer_ids": ["a", "b"], "payment_method": "x"}).status_code == 409
        m = c.get("/api/metrics").json()
        assert m["searches"] >= 1 and m["unlocks"] >= 1


# ---------------------------------------------------------------- stop lengths

def test_next_day_only_search_costs_fewer_requests_and_returns_only_next_day():
    checked = 0
    for o, d in [("JFK", "DEL"), ("SEA", "MIA"), ("LAX", "SYD"), ("BOS", "ATH"), ("SFO", "LHR")]:
        for k in range(3):
            base = SearchRequest(origin=o, destination=d, departure_date=DAY + timedelta(days=k))
            eng, _ = make_engine_mock()
            every = asyncio.run(eng.search(base)).outbound
            if 1 not in {opt.nights for opt in every.stop_options}:
                continue
            eng, _ = make_engine_mock()
            nxt = asyncio.run(eng.search(base.model_copy(update={"stop_nights": [1]}))).outbound
            assert nxt.itineraries and all(i.stop_nights == 1 and i.stop_label == "Next day" for i in nxt.itineraries)
            assert nxt.provider_requests < every.provider_requests
            assert all(any("night" in n for n in i.notices) for i in nxt.itineraries)
            checked += 1
    assert checked >= 3


def test_stop_options_summarise_best_per_length():
    eng, _ = make_engine_mock()
    res = asyncio.run(eng.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY))).outbound
    for opt in res.stop_options:
        bucket = [i for i in res.itineraries if i.stop_nights == opt.nights]
        assert opt.count == len(bucket)
        assert opt.best_savings == max(i.net_savings for i in bucket)


def test_stop_param_validation_and_http():
    assert SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights="1,2").stop_nights == [1, 2]
    assert SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights="any").stop_nights is None
    with pytest.raises(Exception):
        SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights=[5])
    with TestClient(app) as c:
        r = c.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                         "departure_date": DAY.isoformat(), "stop": "2"})
        assert r.status_code == 200
        assert all(i["stop_nights"] == 2 for i in r.json()["outbound"]["itineraries"])
        assert c.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                            "departure_date": DAY.isoformat(), "stop": "9"}).status_code == 422


def make_engine_mock():
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    flights = MockFlightProvider()
    repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())
    return SplicerEngine(S, repo, flights, MockOnTimeProvider(), MockInsuranceProvider()), flights


# ---------------------------------------------------------------- return trips

def _return_search(fee: float = 0.0):
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    settings = Settings(service_fee_usd=fee)
    repo = InMemoryWaypointRepository(settings, graph=MockRouteGraph())
    eng = SplicerEngine(settings, repo, MockFlightProvider(), MockOnTimeProvider(), MockInsuranceProvider())
    req = SearchRequest(origin="SEA", destination="MIA", departure_date=DAY, return_date=DAY + timedelta(days=7))
    return asyncio.run(eng.search(req))


def test_return_trip_is_judged_against_the_whole_trip_fare():
    res = _return_search()
    trip = res.trip
    assert trip is not None and trip.baseline is not None
    # The fare to beat is the cheaper of the round-trip ticket and two one-ways.
    options = [v for v in (trip.round_trip and trip.round_trip.price, trip.one_ways_total) if v is not None]
    assert trip.baseline == pytest.approx(min(options))
    # Every split left on screen makes the whole trip cheaper than that.
    for direction in (res.outbound, res.inbound):
        for it in direction.itineraries:
            assert it.trip is not None
            assert it.trip.total == pytest.approx(it.spliced_price + it.trip.other_direction)
            assert it.trip.total < trip.baseline
            assert it.net_savings == pytest.approx(trip.baseline - it.trip.total, abs=0.01)


def test_round_trip_ticket_beats_splits_when_it_is_cheaper(monkeypatch):
    from app.providers.flights import MockFlightProvider
    # Make every round trip half the price of two one-ways: no split can win.
    real = MockFlightProvider._search_round_trip

    async def cheap(self, *a):
        fares = await real(self, *a)
        for f in fares:
            f.price_cents = (f.outbound.price_cents + f.inbound.price_cents) // 2
        return fares

    monkeypatch.setattr(MockFlightProvider, "_search_round_trip", cheap)
    res = _return_search()
    assert res.trip.verdict == "round_trip"
    assert res.trip.baseline_kind == "round_trip"
    assert res.outbound.itineraries == [] and res.inbound.itineraries == []
    assert res.trip.hidden_not_cheaper > 0
    assert "round-trip" in res.trip.message


def test_return_trip_counts_every_splicer_fee():
    res = _return_search(fee=49.0)
    trip = res.trip
    for direction in (res.outbound, res.inbound):
        for it in direction.itineraries:
            # This split's fee, plus the other direction's fee when that is a split too.
            assert it.trip.other_fee == (49.0 if it.trip.other_kind == "split" else 0.0)
            assert it.savings_after_fee == pytest.approx(it.net_savings - 49.0 - it.trip.other_fee, abs=0.01)
            assert it.savings_after_fee > 0
    assert trip.fees == pytest.approx(49.0 * [trip.best_outbound, trip.best_inbound].count("split"))
    if trip.verdict == "split":
        assert trip.savings - trip.fees > 0
