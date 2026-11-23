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
    assert len([c for c in plan if c.selected_by != "gateway"]) == S.pass2_hubs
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
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, nearby=False)))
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


def _client_with_fee(monkeypatch, fee: str):
    from app.config import get_settings
    monkeypatch.setenv("SPLICER_SERVICE_FEE_USD", fee)
    get_settings.cache_clear()
    return TestClient(app)


def test_unlock_and_metrics_endpoints(monkeypatch):
    # The optional paid unlock: a fee has to be configured, since the default is free.
    with _client_with_fee(monkeypatch, "49") as c:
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
    assert SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights="0,1").stop_nights == [0, 1]
    assert SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights="any").stop_nights is None
    with pytest.raises(Exception):
        SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, stop_nights=[2])
    with TestClient(app) as c:
        r = c.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                         "departure_date": DAY.isoformat(), "stop": "1"})
        assert r.status_code == 200
        assert all(i["stop_nights"] == 1 for i in r.json()["outbound"]["itineraries"])
        assert c.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                            "departure_date": DAY.isoformat(), "stop": "2"}).status_code == 422


def make_engine_mock():
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    flights = MockFlightProvider()
    repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())
    return SplicerEngine(S, repo, flights, MockOnTimeProvider(), MockInsuranceProvider()), flights


# ---------------------------------------------------------------- return trips

def _return_search(fee: float = 0.0, rt_split_hubs: int = 3, origin="SEA", destination="MIA", days=7):
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    settings = Settings(service_fee_usd=fee, rt_split_hubs=rt_split_hubs)
    repo = InMemoryWaypointRepository(settings, graph=MockRouteGraph())
    eng = SplicerEngine(settings, repo, MockFlightProvider(), MockOnTimeProvider(), MockInsuranceProvider())
    req = SearchRequest(origin=origin, destination=destination, departure_date=DAY,
                        return_date=DAY + timedelta(days=days))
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
    res = _return_search(rt_split_hubs=0)        # one-way splits only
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
    if trip.verdict == "round_trip_split":
        assert trip.fees == pytest.approx(49.0)
    else:
        assert trip.fees == pytest.approx(49.0 * [trip.best_outbound, trip.best_inbound].count("split"))
    if trip.verdict == "split":
        assert trip.savings - trip.fees > 0


def test_booking_links_are_free_by_default(monkeypatch):
    monkeypatch.delenv("SPLICER_SERVICE_FEE_USD", raising=False)
    with _client_with_fee(monkeypatch, "0") as c:
        day = (date.today() + timedelta(days=30)).isoformat()
        data = c.post("/api/search", json={"origin": "SEA", "destination": "MIA", "departure_date": day}).json()
        it = data["outbound"]["itineraries"][0]
        assert it["service_fee"] == 0 and it["savings_after_fee"] == it["net_savings"]
        r = c.post("/api/unlock", json={"leg_offer_ids": [l["id"] for l in it["legs"]],
                                        "payment_method": "pm_mock_decline"})
        # No fee: nothing is charged, so even a declining card gets the links.
        assert r.json()["status"] == "unlocked" and r.json()["fee_charged"] == 0


def test_default_search_offers_only_same_day_and_next_day():
    res = _return_search()
    for direction in (res.outbound, res.inbound):
        assert {i.stop_nights for i in direction.itineraries} <= {0, 1}
        assert {o.nights for o in direction.stop_options} <= {0, 1}


def test_tickets_that_fly_through_the_destination_are_dropped():
    from app.engine import SplicerEngine
    from app.waypoints import MockRouteGraph
    from app.providers.flights import MockFlightProvider
    eng = SplicerEngine(S, InMemoryWaypointRepository(S, graph=MockRouteGraph()), MockFlightProvider(),
                        MockOnTimeProvider(), MockInsuranceProvider())
    ends = eng._area(AIRPORTS["JFK"]) | eng._area(AIRPORTS["DEL"])
    assert {"JFK", "EWR", "DEL"} <= ends                       # same-city airports count as the ends
    assert "LHR" not in ends and "HWR" not in ends
    t0 = datetime(2030, 1, 1, tzinfo=timezone.utc)

    def ticket(id, via):
        return FlightOffer(id=id, origin="JFK", destination="HWR", carrier_code="AI", carrier_name="Air India",
                           flight_number="AI102", departs_at=t0, arrives_at=t0 + timedelta(hours=18),
                           departs_local="2030-01-01T00:00", arrives_local="2030-01-01T18:00",
                           duration_minutes=1080, stops=len(via), price_cents=80000, via=via)

    kept = eng.drop_backtracks([ticket("via_del", ["DEL"]), ticket("via_lhr", ["LHR"]),
                                ticket("via_ewr", ["EWR"]), ticket("nonstop", [])], ends)
    assert [o.id for o in kept] == ["via_lhr", "nonstop"]


def test_identical_flight_pairs_are_listed_once():
    from app.arbitrage import rank
    res = _return_search()
    its = res.outbound.itineraries
    assert its
    twin = its[0].model_copy(update={"id": "twin", "net_savings": its[0].net_savings - 1})
    ranked = rank([its[0], twin], per_waypoint=3, limit=20)
    assert [i.id for i in ranked] == [its[0].id]
    for direction in (res.outbound, res.inbound):
        pairs = [tuple((l.flight_number, l.departs_at) for l in i.legs) for i in direction.itineraries]
        assert len(pairs) == len(set(pairs))


# ---------------------------------------------------------------- round-trip splits

def test_round_trip_splits_fit_inside_ticket_a_and_beat_the_trip_fare():
    from app.data.airports import AIRPORTS as A
    from app.matching import self_transfer_mct
    res = _return_search(origin="ORD", destination="FRA", days=14)
    assert res.round_trip_splits, "expected at least one round-trip split on the mock inventory"
    trip = res.trip
    for sp in res.round_trip_splits:
        a, b = sp.to_hub, sp.hub_to_destination
        assert (a.outbound.origin, a.outbound.destination) == ("ORD", sp.hub.iata)
        assert (b.outbound.origin, b.outbound.destination) == (sp.hub.iata, "FRA")
        floor = self_transfer_mct(A["ORD"], A[sp.hub.iata], A["FRA"], Settings()) + Settings().safety_buffer
        # Ticket B leaves after ticket A lands, and lands back before ticket A leaves, with time to transfer.
        assert (b.outbound.departs_at - a.outbound.arrives_at).total_seconds() / 60 >= floor
        assert (a.inbound.departs_at - b.inbound.arrives_at).total_seconds() / 60 >= floor
        assert sp.total == pytest.approx(a.price + b.price)
        assert sp.total < trip.baseline and sp.savings == pytest.approx(trip.baseline - sp.total, abs=0.01)
        assert any("cancel the rest of that ticket" in n for n in sp.notices)
    savings = [sp.savings for sp in res.round_trip_splits]
    assert savings == sorted(savings, reverse=True)


def test_round_trip_split_date_changes_are_spelled_out():
    from datetime import datetime as dt
    from app.data.airports import AIRPORTS as A
    from app.models import FlightOffer, TripFare
    from app.roundtrip import Match, date_changes

    def leg(o, d, dep, arr):
        return FlightOffer(id=f"{o}{d}{dep}", origin=o, destination=d, carrier_code="XX", carrier_name="X",
                           flight_number="XX1", departs_at=dt.fromisoformat(dep + "+00:00"),
                           arrives_at=dt.fromisoformat(arr + "+00:00"), departs_local=dep, arrives_local=arr,
                           duration_minutes=60, price_cents=100)

    def fare(out, back):
        return TripFare(id=out.id + back.id, price_cents=100, currency="USD", outbound=out, inbound=back, source="t")

    regular = fare(leg("DFW", "ISB", "2026-12-14T11:00", "2026-12-15T20:00"),
                   leg("ISB", "DFW", "2026-12-28T04:00", "2026-12-28T18:00"))
    a = fare(leg("DFW", "DXB", "2026-12-14T11:30", "2026-12-15T12:15"),
             leg("DXB", "DFW", "2026-12-28T02:40", "2026-12-28T09:30"))
    b = fare(leg("DXB", "ISB", "2026-12-15T21:00", "2026-12-16T01:00"),
             leg("ISB", "DXB", "2026-12-27T18:00", "2026-12-27T20:30"))
    changes = date_changes(Match(A["DXB"], a, b, 0, 0, 0, 0, 120), A["DEL"].__class__(
        "ISB", "Islamabad Intl", "Islamabad", "PK", 33.5, 72.8, "Asia/Karachi", 2.5), date(2026, 12, 28), regular)
    assert changes == [
        "Leave Islamabad on Dec 27 instead of Dec 28 (1 day earlier)",
        "Arrive in Islamabad on Dec 16, 1 day later than the regular ticket",
    ]


def test_one_way_searches_do_not_run_round_trip_logic():
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    eng = SplicerEngine(Settings(), InMemoryWaypointRepository(Settings(), graph=MockRouteGraph()), MockFlightProvider(),
                        MockOnTimeProvider(), MockInsuranceProvider())
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    assert res.trip is None and res.round_trip_splits == []


# ---------------------------------------------------------------- price accuracy

def _mock_engine(hints=None):
    from app.providers.flights import MockFlightProvider
    from app.waypoints import MockRouteGraph
    return SplicerEngine(Settings(), InMemoryWaypointRepository(Settings(), graph=MockRouteGraph()),
                         MockFlightProvider(), MockOnTimeProvider(), MockInsuranceProvider(), fx=FxRates(),
                         hints=hints)


def test_checked_bag_prices_every_ticket_with_a_bag():
    eng = _mock_engine()
    q = dict(origin="ORD", destination="FRA", departure_date=DAY, return_date=DAY + timedelta(days=14))
    plain = asyncio.run(eng.search(SearchRequest(**q)))
    bags = asyncio.run(eng.search(SearchRequest(**q, checked_bag=True)))
    assert bags.outbound.baseline.price > plain.outbound.baseline.price
    assert bags.outbound.baseline.bag_pricing == "estimated"
    assert plain.outbound.baseline.bag_pricing is None
    for it in bags.outbound.itineraries:
        # A split pays the bag fee on both tickets, so it is priced that way too.
        assert all(leg.bag_pricing == "estimated" for leg in it.legs)


def test_response_says_when_prices_were_checked():
    res = asyncio.run(_mock_engine().search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    assert res.meta.prices_checked_at is not None
    assert datetime.now(timezone.utc) - res.meta.prices_checked_at < timedelta(minutes=5)


def test_cached_hints_only_show_when_cheaper_than_live():
    from app.models import PriceHint

    class Hints:
        def __init__(self, price):
            self.price = price

        async def cheapest(self, o, d, out, back, label):
            return PriceHint(route=f"{o}-{d}", label=label, price=self.price, currency="USD", source="test")

    q = SearchRequest(origin="ORD", destination="FRA", departure_date=DAY, return_date=DAY + timedelta(days=14))
    cheap = asyncio.run(_mock_engine(Hints(1.0)).search(q))
    assert cheap.price_hints and all(h.live_price and h.price < h.live_price for h in cheap.price_hints)
    assert cheap.price_hints[0].label == "Whole trip, one ticket"
    dear = asyncio.run(_mock_engine(Hints(99999.0)).search(q))
    assert dear.price_hints == []
    with_bag = asyncio.run(_mock_engine(Hints(1.0)).search(q.model_copy(update={"checked_bag": True})))
    assert with_bag.price_hints == []      # cached fares don't include bags: not comparable


def test_no_split_still_offers_the_regular_ticket_with_links_and_alternatives():
    t0 = datetime(2030, 1, 1, tzinfo=timezone.utc)

    def offer(n, price, stops, minutes):
        return FlightOffer(id=f"o{n}", origin="JFK", destination="LAX", carrier_code="B6", carrier_name="JetBlue",
                           flight_number=f"B6{n}", departs_at=t0 + timedelta(hours=n),
                           arrives_at=t0 + timedelta(hours=n, minutes=minutes),
                           departs_local="2030-01-01T06:00", arrives_local="2030-01-01T09:00",
                           duration_minutes=minutes, stops=stops, price_cents=price)

    alts = SplicerEngine._alternatives([offer(1, 15000, 1, 500), offer(2, 15500, 1, 600),
                                        offer(3, 18000, 0, 380), offer(4, 30000, 0, 330)])
    assert [a.tag for a in alts] == ["Cheapest nonstop", "Fastest", "Next cheapest"]
    assert [a.flight.id for a in alts] == ["o3", "o4", "o2"]
    assert SplicerEngine._alternatives([offer(1, 15000, 0, 380)]) == []

    res = asyncio.run(_mock_engine().search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    assert res.outbound.baseline_links and res.outbound.baseline_links[0].provider_name == "Google Flights"


def test_fare_grid_costs_one_request_per_trip_length_not_one_per_cell():
    eng = _mock_engine()
    one_way = asyncio.run(eng.fare_grid(SearchRequest(origin="ORD", destination="FRA", departure_date=DAY, flex_days=2)))
    assert len(one_way.cells) == 5 and one_way.requests == 1 and one_way.return_dates == []
    rt = asyncio.run(eng.fare_grid(SearchRequest(origin="ORD", destination="FRA", departure_date=DAY,
                                                 return_date=DAY + timedelta(days=14), flex_days=1)))
    assert len(rt.departure_dates) == 3 and len(rt.return_dates) == 3
    assert len(rt.cells) == 9 and rt.requests == 5                    # trip lengths 12..16 days
    assert rt.cheapest.price == min(c.price for c in rt.cells if c.price is not None)
    assert {(c.departure_date, c.return_date) for c in rt.cells} == {
        (d, r) for d in rt.departure_dates for r in rt.return_dates}


# ---------------------------------------------------------------- two-wave search + region hubs

def test_region_hubs_get_slots_before_geometry():
    from app import regions
    s = Settings(pass2_hubs=8, exploration_hubs=0, region_hub_slots=3, gateway_slots=0)
    plan = Pass1Planner(s, InMemoryWaypointRepository(s), None, None).plan(AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, None)
    picked = [c.waypoint.airport.iata for c in plan if c.selected_by == "region_hub"]
    expected = [h for h in regions.hubs_between("US", "IN") if h in AIRPORTS][:3]
    assert picked == expected and picked[0] == "DOH"


def test_gateways_skip_airports_without_long_haul_service():
    from app import regions
    s = Settings(pass2_hubs=6, gateway_slots=4)
    gws = Pass1Planner(s, InMemoryWaypointRepository(s), None, None).gateways(AIRPORTS["DFW"], AIRPORTS["DEL"])
    for w in gws:
        assert regions.is_long_haul_gateway(w.airport.iata, w.airport.country) is not False
    assert "LAS" not in {w.airport.iata for w in gws} and "PHX" not in {w.airport.iata for w in gws}


def test_wave_two_follows_the_family_that_won_in_wave_one():
    from app import regions
    prices = {("JFK", "DEL"): (100000, "USD"), ("JFK", "DOH"): (30000, "USD"), ("DOH", "DEL"): (20000, "USD")}
    s = Settings(pass2_hubs=10, wave1_hubs=3, region_hub_slots=1, exploration_hubs=0, gateway_slots=0,
                 wave2_pool=30)
    eng, flights = engine_with(prices, settings=s, routes=None)
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, nearby=False)))
    ob = res.outbound
    assert any(i.waypoint.iata == "DOH" for i in ob.itineraries)            # wave 1 found the Doha splice
    considered = [w.airport.iata for w in ob.waypoints_considered]
    wave1, wave2 = considered[:3], considered[3:]
    assert "DOH" in wave1 and wave2
    first = AIRPORTS[wave2[0]]
    assert regions.region_of(first.country) == "middle_east"                # Doha won: try its neighbours next
    assert ob.provider_requests <= s.max_requests_per_direction


def test_two_wave_can_be_switched_off():
    prices = {("JFK", "DEL"): (100000, "USD"), ("JFK", "DOH"): (30000, "USD"), ("DOH", "DEL"): (20000, "USD")}
    s = Settings(pass2_hubs=10, wave1_hubs=3, two_wave=False, gateway_slots=0)
    eng, _ = engine_with(prices, settings=s, routes=None)
    res = asyncio.run(eng.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY, nearby=False)))
    assert len(res.outbound.waypoints_considered) == 10                      # one shortlist of pass2_hubs
