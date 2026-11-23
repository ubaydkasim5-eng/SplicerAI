"""Seller price check, nearby airports and positioning gateways."""
import asyncio
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app import metros, sellers
from app.config import Settings
from app.data.airports import AIRPORTS, load_world_airports
from app.engine import SplicerEngine
from app.main import app
from app.models import SearchRequest
from app.planner import Pass1Planner
from app.providers.flights import IgnavFlightProvider, MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider
from app.waypoints import InMemoryWaypointRepository, MockRouteGraph

S = Settings()
DAY = date.today() + timedelta(days=30)


def make_engine(settings=S):
    flights = MockFlightProvider()
    repo = InMemoryWaypointRepository(settings, graph=MockRouteGraph())
    return SplicerEngine(settings, repo, flights, MockOnTimeProvider(), MockInsuranceProvider()), flights


# ---- seller price check

def test_seller_check_lists_shops_cheapest_first_and_counts_one_request():
    flights = MockFlightProvider()
    offers = asyncio.run(flights.search("JFK", "LHR", DAY))
    before = flights.total_requests
    [res] = asyncio.run(sellers.check(flights, [offers[0].id]))
    assert not res.expired and res.sellers
    prices = [r.price for r in res.sellers]
    assert prices == sorted(prices)
    assert res.cheapest.price == prices[0]
    assert res.saving == max(0.0, round(res.search_price - prices[0], 2))
    assert any(r.kind == "airline" for r in res.sellers)
    asyncio.run(sellers.check(flights, [offers[0].id]))      # cached: no second request
    assert flights.total_requests == before + 1


def test_seller_check_reports_expired_tickets():
    [res] = asyncio.run(sellers.check(MockFlightProvider(), ["mock_gone"]))
    assert res.expired and res.message


def test_round_trip_tickets_can_be_seller_checked():
    flights = MockFlightProvider()
    fares = asyncio.run(flights.search_round_trip("JFK", "LHR", DAY, DAY + timedelta(days=7)))
    [res] = asyncio.run(sellers.check(flights, [fares[0].id]))
    assert not res.expired and res.search_price == fares[0].price_cents / 100


def test_ignav_seller_parse_keeps_whole_ticket_options_only():
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"booking_options": [
                {"legs": ["outbound", "inbound"], "links": [
                    {"provider_name": "Air Canada", "provider_type": "airline", "url": "https://ac",
                     "price": {"amount": "1100", "currency": "USD"}, "specificity": "exact_flight"},
                    {"provider_name": "Mytrip", "provider_type": "third_party", "url": "https://mt",
                     "price": {"amount": "1073.40", "currency": "USD"}, "specificity": "search_results"}]},
                {"legs": ["outbound"], "links": [
                    {"provider_name": "Half", "provider_type": "third_party", "url": "https://h",
                     "price": {"amount": "400", "currency": "USD"}}]},
            ]}

    p = IgnavFlightProvider("k")

    async def post(*a, **k):
        return R()
    p.client.post = post
    offer = asyncio.run(MockFlightProvider().search("JFK", "LHR", DAY))[0]
    rows = asyncio.run(p._seller_prices(offer, {"ignav_id": "x"}))
    assert [r.name for r in rows] == ["Air Canada", "Mytrip"]
    assert rows[0].kind == "airline" and rows[0].exact and not rows[1].exact
    assert rows[1].price == 1073.40


def test_sellers_endpoint():
    with TestClient(app) as c:
        r = c.post("/api/sellers", json={"offer_ids": ["nope"]})
        assert r.status_code == 200 and r.json()[0]["expired"]
        assert c.post("/api/sellers", json={"offer_ids": []}).status_code == 422


# ---- nearby airports

def test_metro_groups():
    w = load_world_airports()
    assert [a.iata for a in metros.nearby(w["DFW"], w)] == ["DAL"]
    assert [a.iata for a in metros.nearby(w["LHR"], w)] == ["LGW", "STN"]
    assert metros.nearby(w["JFK"], w, limit=1)[0].iata == "EWR"


def test_nearby_search_adds_alternate_airports_and_labels_them():
    engine, flights = make_engine()
    req = SearchRequest(origin="JFK", destination="LHR", departure_date=DAY, nearby=False)
    plain = asyncio.run(engine.search(req))
    near = asyncio.run(engine.search(req.model_copy(update={"nearby": True})))
    assert near.outbound.provider_requests > plain.outbound.provider_requests
    for it in near.outbound.itineraries:
        l1, l2 = it.legs
        assert l1.origin in ("JFK", "EWR") and l2.destination in ("LHR", "LGW")
        if l1.origin == "EWR":
            assert any(t.startswith("Leaves from") and "EWR" in t for t in it.tricks)
        if l2.destination == "LGW":
            assert any(t.startswith("Lands at") and "LGW" in t for t in it.tricks)
    for alt in near.outbound.alternatives:
        if alt.tag.startswith(("From", "Into")):
            assert alt.flight.price < near.outbound.baseline.price
    # Off by default: every ticket uses the airports typed.
    for it in plain.outbound.itineraries:
        assert it.legs[0].origin == "JFK" and it.legs[-1].destination == "LHR" and not any(
            t.startswith(("Leaves", "Lands")) for t in it.tricks)


# ---- positioning gateways

def test_gateways_bring_you_closer_and_skip_domestic_trips():
    w = load_world_airports()
    planner = Pass1Planner(S, InMemoryWaypointRepository(S, airports=w))
    from app import geo
    for o, d in [("SEA", "LHR"), ("DFW", "DXB"), ("DEN", "CDG")]:
        a, b = w[o], w[d]
        dist = geo.haversine_km(a.point, b.point)
        gws = planner.gateways(a, b)
        assert len(gws) <= S.gateway_slots
        for g in gws:
            assert g.detour_ratio <= S.gateway_max_detour
            assert g.airport.country in (a.country, b.country)
            closer = (geo.haversine_km(g.airport.point, b.point) if g.airport.country == a.country
                      else geo.haversine_km(a.point, g.airport.point))
            assert closer < dist
    assert planner.gateways(w["SEA"], w["MIA"]) == []


def test_gateway_splits_are_labelled_as_positioning():
    engine, _ = make_engine()
    res = asyncio.run(engine.search(SearchRequest(origin="DFW", destination="DXB", departure_date=DAY)))
    gateways = {w.airport.iata for w in res.outbound.waypoints_considered if w.selected_by == "gateway"}
    assert gateways
    for it in res.outbound.itineraries:
        assert (it.waypoint.iata in gateways) == any(t.startswith("Positioning") for t in it.tricks)
