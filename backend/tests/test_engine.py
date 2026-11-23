from dataclasses import replace
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import geo, risk
from app.arbitrage import rank
from app.checkout import BookingQueue, CheckoutService, CheckoutValidationError
from app.config import Settings
from app.data.airports import AIRPORTS
from app.engine import SplicerEngine
from app.main import app
from app.matching import match_connections, self_transfer_mct
from app.models import CheckoutRequest, CheckoutStatus, FlightOffer, Passenger, RiskLevel, SearchRequest, SpliceMode
from app.providers.flights import MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider, MockPaymentGateway
from app.waypoints import InMemoryWaypointRepository, MockRouteGraph, RouteGraph, TableRouteGraph

S = Settings()
DAY = date.today() + timedelta(days=30)
T0 = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
PAX = [Passenger(given_name="Test", family_name="Traveller", born_on=date(1990, 1, 1), email="t@example.com")]


def offer(id, o, d, dep_min, dur=120, cents=10000, cur="USD"):
    dep = T0 + timedelta(minutes=dep_min)
    arr = dep + timedelta(minutes=dur)
    return FlightOffer(id=id, origin=o, destination=d, carrier_code="XN", carrier_name="N", flight_number="XN1",
                       departs_at=dep, arrives_at=arr, departs_local="", arrives_local="",
                       duration_minutes=dur, price_cents=cents, currency=cur)


# ---- Module B ----

def test_haversine_known_distance():
    d = geo.haversine_km(AIRPORTS["JFK"].point, AIRPORTS["LHR"].point)
    assert 5530 < d < 5560


def test_track_distances():
    a, b = (0.0, 0.0), (0.0, 90.0)
    cross, along = geo.track_distances(a, b, (10.0, 45.0))
    assert cross == pytest.approx(10 * 111.195, rel=0.01)
    assert along == pytest.approx(45 * 111.195, rel=0.01)
    assert geo.track_distances(a, b, (0.0, -10.0))[1] < 0


def test_bbox_follows_great_circle_bulge():
    # SFO->LHR arcs far north of both endpoints; the box must reach it.
    boxes = geo.corridor_bboxes(AIRPORTS["SFO"].point, AIRPORTS["LHR"].point, 300)
    assert max(b[3] for b in boxes) > 62


def test_bbox_splits_at_antimeridian():
    boxes = geo.corridor_bboxes(AIRPORTS["LAX"].point, AIRPORTS["SYD"].point, 500)
    assert len(boxes) == 2
    assert geo.in_bboxes(AIRPORTS["HNL"].point, boxes)
    assert not geo.in_bboxes(AIRPORTS["LHR"].point, boxes)


def test_waypoints_respect_corridor_rules():
    repo = InMemoryWaypointRepository(S)
    o, d = AIRPORTS["JFK"], AIRPORTS["DEL"]
    wps = repo.find_waypoints(o, d)
    codes = [w.airport.iata for w in wps]
    assert 0 < len(wps) <= S.max_waypoints
    assert "JFK" not in codes and "DEL" not in codes
    assert "EWR" not in codes            # same metro as origin
    assert "LHR" in codes                # on the way
    assert "SYD" not in codes and "GRU" not in codes
    assert all(w.detour_ratio <= S.max_detour_ratio for w in wps)
    assert codes == [w.airport.iata for w in sorted(wps, key=lambda w: (-w.traffic_score, w.airport.iata))]


def test_proximity_outranks_raw_traffic():
    repo = InMemoryWaypointRepository(S)
    codes = [w.airport.iata for w in repo.find_waypoints(AIRPORTS["SFO"], AIRPORTS["LHR"])]
    assert "DUB" in codes                 # on the path, mid-size
    # Twice the traffic but 16% out of the way: it may make the list, but ranks below Dublin.
    assert "DFW" not in codes or codes.index("DUB") < codes.index("DFW")
    wps = repo.find_waypoints(AIRPORTS["LAX"], AIRPORTS["SYD"])
    assert wps.index(next(w for w in wps if w.airport.iata == "HNL")) < 4   # on the way: near the top


def test_waypoints_are_direction_independent():
    import itertools
    repo = InMemoryWaypointRepository(S)
    for a, b in itertools.combinations(AIRPORTS.values(), 2):
        fwd = {w.airport.iata for w in repo.find_waypoints(a, b)}
        back = {w.airport.iata for w in repo.find_waypoints(b, a)}
        assert fwd == back, (a.iata, b.iata)


def test_route_graph_requires_edges_to_both_ends():
    A = AIRPORTS
    plain = [w.airport.iata for w in InMemoryWaypointRepository(S).find_waypoints(A["SIN"], A["LHR"])]
    assert "DEL" in plain and "AMS" in plain

    # Graph in which Delhi has no flight to London, and Amsterdam only a thin one.
    full = {(a, b): 28 for a in A for b in A if a != b}
    full[("DEL", "LHR")] = 0
    full[("AMS", "LHR")] = 7
    wide = Settings(max_waypoints=99)
    base = {w.airport.iata: w for w in InMemoryWaypointRepository(wide).find_waypoints(A["SIN"], A["LHR"])}
    wps = InMemoryWaypointRepository(wide, graph=TableRouteGraph(full)).find_waypoints(A["SIN"], A["LHR"])
    by_code = {w.airport.iata: w for w in wps}
    assert "DEL" not in by_code                       # dead-end waypoint removed
    assert by_code["AMS"].weekly_frequency == 7       # thinner leg reported
    assert by_code["AMS"].traffic_score == pytest.approx(base["AMS"].traffic_score / 3, abs=0.02)
    assert by_code["FRA"].traffic_score == base["FRA"].traffic_score     # 28/week: full weight

    # Unknown edges (no data) must not exclude anything.
    assert [w.airport.iata for w in InMemoryWaypointRepository(S, graph=RouteGraph()).find_waypoints(A["SIN"], A["LHR"])] == plain
    assert [w.airport.iata for w in InMemoryWaypointRepository(S, graph=TableRouteGraph({})).find_waypoints(A["SIN"], A["LHR"])] == plain


def test_mock_graph_waypoints_all_have_flights_both_ways():
    async def go():
        flights = MockFlightProvider()
        repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())
        for o, d in [("JFK", "DEL"), ("SEA", "MIA"), ("LOS", "NRT"), ("LIS", "WAW")]:
            wps = repo.find_waypoints(AIRPORTS[o], AIRPORTS[d])
            assert wps
            for w in wps:
                assert await flights.search(o, w.airport.iata, DAY), (o, w.airport.iata)
                assert await flights.search(w.airport.iata, d, DAY), (w.airport.iata, d)
    asyncio.run(go())


def test_bbox_prefilter_never_drops_a_valid_waypoint():
    from app.waypoints import rank_candidates
    repo = InMemoryWaypointRepository(S)
    for o, d in [("JFK", "DEL"), ("LAX", "SYD"), ("SFO", "LHR"), ("AKL", "SCL"), ("HND", "SEA"), ("LIS", "WAW")]:
        a, b = AIRPORTS[o], AIRPORTS[d]
        full = rank_candidates(a, b, AIRPORTS.values(), S)
        assert repo.find_waypoints(a, b) == full, (o, d)


# ---- Module C ----

def test_matching_rules():
    # Leg 1 lands Jan 1 14:00 (UTC hub). Buckets follow hub-local calendar days.
    leg1 = [offer("a", "AAA", "HUB", 0, dur=120)]
    at = lambda id, layover, **kw: offer(id, "HUB", "BBB", 120 + layover, **kw)  # noqa: E731
    leg2 = [
        offer("before", "HUB", "BBB", 60),               # departs before landing
        at("under_mct", 90),
        at("too_quick", 110),                            # over MCT + buffer, but under the 2 h floor
        at("quick", 150),                                # a quick connection: offered and labelled
        at("same_lo", 240),                              # 18:00 same day
        at("same_late", 9 * 60),                         # 23:00 same day
        at("overnight_wait", 11 * 60),                   # 01:00 next day, 11 h in the airport
        at("short_night", 12 * 60 + 30),       # 02:30 next day, 12.5 h: a real (short) night
        at("next_day", 20 * 60),                         # Jan 2 10:00
        at("two_days", 44 * 60),                         # Jan 3 10:00
        at("three_days", 68 * 60),                       # Jan 4 10:00
        at("four_days", 92 * 60),                        # Jan 5: beyond any stop length
        at("eur", 300, cur="EUR"),
    ]
    got = {c.leg2.id: c for c in match_connections(leg1, leg2, 120, S)}
    # Same day and next day only: 2- and 3-day stops are not offered.
    assert list(got) == ["quick", "same_lo", "same_late", "overnight_wait", "short_night", "next_day"]
    assert [got[k].stop_nights for k in got] == [0, 0, 0, 0, 1, 1]
    # Crossing a border at the split needs at least 3 h.
    intl = {c.leg2.id for c in match_connections(leg1, leg2, 120, S, international=True)}
    assert "quick" not in intl and "same_lo" in intl
    longer = {c.leg2.id for c in match_connections(leg1, leg2, 120, replace(S, max_stop_nights=3))}
    assert {"two_days", "three_days"} <= longer and "four_days" not in longer      # still configurable
    assert got["same_lo"].mode == SpliceMode.express and got["same_lo"].buffer_minutes == 120
    assert got["next_day"].mode == SpliceMode.stopover
    only_next = match_connections(leg1, leg2, 120, S, allowed_nights=[1])
    assert {c.leg2.id for c in only_next} == {"short_night", "next_day"}


def test_stop_buckets_use_hub_local_dates():
    # Lands 14:00 UTC = 23:00 in Tokyo; leaving 11:00 UTC next day = 20:00 Tokyo the day after landing.
    leg1 = [offer("a", "AAA", "HUB", 0, dur=120)]
    leg2 = [offer("b", "HUB", "BBB", 120 + 21 * 60)]
    assert match_connections(leg1, leg2, 120, S)[0].stop_nights == 1                     # UTC: next day
    assert match_connections(leg1, leg2, 120, S, hub_tz="Asia/Tokyo")[0].stop_nights == 1
    leg2 = [offer("c", "HUB", "BBB", 120 + 9 * 60)]                                    # 08:00 Tokyo next day
    assert match_connections(leg1, leg2, 120, S, hub_tz="Asia/Tokyo")[0].stop_nights == 0   # overnight wait


def test_express_floor_never_drops_below_mct_plus_buffer():
    leg1 = [offer("a", "AAA", "HUB", 0, dur=120)]
    leg2 = [offer("x", "HUB", "BBB", 120 + 250)]
    assert match_connections(leg1, leg2, 120, S)                 # 250 >= max(120, 135)
    assert not match_connections(leg1, leg2, 240, S)             # 250 <  240 + 15


def test_international_self_transfer_raises_mct():
    A = AIRPORTS
    assert self_transfer_mct(A["SEA"], A["DEN"], A["MIA"], S) == A["DEN"].mct_minutes
    assert self_transfer_mct(A["JFK"], A["LHR"], A["DEL"], S) == A["LHR"].mct_minutes + 30


# ---- Module D ----

@pytest.mark.parametrize("layover,otp,level", [
    (120 + 180, 0.90, RiskLevel.low),
    (120 + 60, 0.80, RiskLevel.medium),
    (120 + 20, 0.95, RiskLevel.high),     # tight buffer overrides a great on-time rate
    (120 + 300, 0.60, RiskLevel.medium),  # unreliable inbound can never be low
    (120 + 40, 0.65, RiskLevel.high),
])
def test_risk_levels(layover, otp, level):
    r = risk.assess(layover, 120, otp)
    assert r.level == level
    assert r.buffer_minutes == layover - 120
    assert {RiskLevel.low: r.score >= 75, RiskLevel.medium: 50 <= r.score < 75, RiskLevel.high: r.score < 50}[level]


def test_risk_is_deterministic_and_monotonic():
    assert risk.assess(200, 120, 0.8) == risk.assess(200, 120, 0.8)
    scores = [risk.assess(120 + b, 120, 0.8).score for b in range(30, 200, 10)]
    assert scores == sorted(scores)


# ---- Module E + full pipeline ----

def make_engine():
    flights = MockFlightProvider()
    repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())
    return SplicerEngine(S, repo, flights, MockOnTimeProvider(), MockInsuranceProvider()), flights


def test_search_arithmetic_and_ordering():
    engine, _ = make_engine()
    found_any = False
    modes = set()
    for o, d in [("JFK", "DEL"), ("SEA", "MIA"), ("LAX", "SYD"), ("BOS", "ATH")]:
        res = asyncio.run(engine.search(SearchRequest(origin=o, destination=d, departure_date=DAY, nearby=False)))
        ob = res.outbound
        assert ob.baseline is not None
        savings = [i.net_savings for i in ob.itineraries]
        assert savings == sorted(savings, reverse=True)
        per_hub = {}
        for it in ob.itineraries:
            found_any = True
            l1, l2 = it.legs
            assert l1.origin == o and l2.destination == d and l1.destination == l2.origin == it.waypoint.iata
            assert it.spliced_price == pytest.approx(l1.price + l2.price)
            assert it.net_savings == pytest.approx(ob.baseline.price - it.spliced_price)
            assert it.net_savings > 0
            assert l2.departs_at > l1.arrives_at
            assert it.layover_minutes >= it.mct_minutes + S.safety_buffer
            assert it.layover_minutes >= S.quick_min_layover
            if it.stop_nights == 0:
                assert it.mode == SpliceMode.express and it.layover_minutes <= S.day_stop_max_layover
            else:
                assert it.mode == SpliceMode.stopover and it.layover_minutes >= S.stopover_min_layover
                assert it.stop_nights <= S.max_stop_nights
            modes.add(it.mode)
            per_hub[(it.stop_nights, it.waypoint.iata)] = per_hub.get((it.stop_nights, it.waypoint.iata), 0) + 1
        # Up to per_waypoint from each shortlist (biggest saving, best value, fastest).
        assert all(n <= 3 * S.max_itineraries_per_waypoint for n in per_hub.values())
    assert found_any
    assert modes == {SpliceMode.express, SpliceMode.stopover}   # every stop length evaluated by default


def test_search_is_deterministic_and_handles_round_trip():
    engine, _ = make_engine()
    req = SearchRequest(origin="SEA", destination="MIA", departure_date=DAY, return_date=DAY + timedelta(days=7))
    a = asyncio.run(engine.search(req))
    b = asyncio.run(make_engine()[0].search(req))
    assert [i.id for i in a.outbound.itineraries] == [i.id for i in b.outbound.itineraries]
    assert a.inbound is not None and a.inbound.origin.iata == "MIA" and a.inbound.date == req.return_date


def test_passenger_count_scales_prices():
    engine, _ = make_engine()
    one = asyncio.run(engine.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY)))
    two = asyncio.run(engine.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY, passengers=2)))
    assert two.outbound.baseline.price == pytest.approx(2 * one.outbound.baseline.price)


# ---- Module F ----

def run_checkout(mutate=None, **req_kw):
    async def go():
        engine, flights = make_engine()
        payments, insurance = MockPaymentGateway(), MockInsuranceProvider()
        queue = BookingQueue(workers=2, timeout=5)
        svc = CheckoutService(S, flights, payments, insurance, queue, MockOnTimeProvider(), InMemoryWaypointRepository(S))
        res = await engine.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY))
        it = res.outbound.itineraries[0]
        ids = [l.id for l in it.legs]
        if mutate:
            mutate(flights, payments, insurance, ids)
        kw = dict(leg_offer_ids=ids, passengers=PAX, payment_method="pm_mock_ok")
        kw.update(req_kw)
        try:
            out = await svc.execute(CheckoutRequest(**kw))
            again = await svc.execute(CheckoutRequest(**kw)) if kw.get("idempotency_key") else None
        finally:
            await queue.stop()
        return out, again, it, flights, payments
    return asyncio.run(go())


def test_checkout_success_captures_exact_fare():
    out, _, it, flights, payments = run_checkout()
    assert out.status == CheckoutStatus.confirmed
    assert [b.status for b in out.bookings] == ["confirmed", "confirmed"]
    assert out.amount_charged == pytest.approx(it.spliced_price)
    p = payments.payments[out.payment_reference]
    assert p["status"] == "captured" and p["captured"] == round(it.spliced_price * 100)
    assert list(flights.orders.values()) == ["confirmed", "confirmed"]


def test_checkout_rolls_back_when_one_leg_fails():
    out, _, _, flights, payments = run_checkout(lambda f, p, i, ids: f.fail_offer_ids.add(ids[1]))
    assert out.status == CheckoutStatus.rolled_back
    assert [b.status for b in out.bookings] == ["cancelled", "failed"]
    assert out.amount_charged == 0
    assert payments.payments[out.payment_reference]["status"] == "voided"
    assert list(flights.orders.values()) == ["cancelled"]


def test_checkout_flags_incomplete_rollback():
    def mutate(f, p, i, ids):
        f.fail_offer_ids.add(ids[0])
        original = f.cancel
        async def failing_cancel(order_id):
            f.fail_cancel_order_ids.add(order_id)
            return await original(order_id)
        f.cancel = failing_cancel
    out, _, _, _, payments = run_checkout(mutate)
    assert out.status == CheckoutStatus.rollback_incomplete
    assert [b.status for b in out.bookings] == ["failed", "cancel_failed"]
    assert out.amount_charged == 0 and out.warnings
    assert payments.payments[out.payment_reference]["status"] == "voided"


def test_checkout_declined_card_books_nothing():
    out, _, _, flights, _ = run_checkout(payment_method=MockPaymentGateway.DECLINE_TOKEN)
    assert out.status == CheckoutStatus.payment_declined
    assert out.bookings == [] and flights.orders == {}


def test_checkout_protection_charged_only_when_issued():
    out, _, it, _, _ = run_checkout(add_protection=True)
    assert out.protection_policy_id
    assert out.amount_charged == pytest.approx(it.spliced_price + it.protection_quote.amount)

    def fail_insurer(f, p, i, ids):
        i.fail = True
    out, _, it, _, _ = run_checkout(fail_insurer, add_protection=True)
    assert out.status == CheckoutStatus.confirmed and out.protection_policy_id is None
    assert out.amount_charged == pytest.approx(it.spliced_price) and out.warnings


def test_checkout_is_idempotent():
    out, again, _, flights, _ = run_checkout(idempotency_key="abc-123")
    assert again == out
    assert len(flights.orders) == 2


def test_checkout_rejects_unknown_or_mismatched_offers():
    with pytest.raises(CheckoutValidationError):
        run_checkout(leg_offer_ids=["nope", "nada"])
    with pytest.raises(CheckoutValidationError):
        run_checkout(lambda f, p, i, ids: ids.reverse())


def test_booking_queue_runs_jobs_in_parallel_and_retries_only_retryable():
    from app.providers.flights import BookingError

    async def go():
        q = BookingQueue(workers=3, timeout=1, max_attempts=2)
        running = peak = 0
        calls = {"retry": 0, "fatal": 0}

        async def slow():
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return "ok"

        async def flaky():
            calls["retry"] += 1
            if calls["retry"] == 1:
                raise BookingError("blip", retryable=True)
            return "recovered"

        async def fatal():
            calls["fatal"] += 1
            raise BookingError("no")

        async def hang():
            await asyncio.sleep(10)

        try:
            assert await asyncio.gather(*(q.submit(slow) for _ in range(3))) == ["ok"] * 3
            assert peak == 3
            assert await q.submit(flaky) == "recovered"
            with pytest.raises(BookingError):
                await q.submit(fatal)
            assert calls["fatal"] == 1
            with pytest.raises(BookingError, match="timed out"):
                await q.submit(hang)
            assert await q.submit(slow) == "ok"   # workers survive failures
        finally:
            await q.stop()
    asyncio.run(go())


# ---- Module A: HTTP ----

def test_http_api():
    with TestClient(app) as c:
        assert c.get("/health").json()["inventory"] == "mock"
        assert any(a["iata"] == "LHR" for a in c.get("/api/airports", params={"q": "lond"}).json())

        body = {"origin": " sea ", "destination": "mia", "departure_date": DAY.isoformat()}
        r = c.post("/api/search", json=body)
        assert r.status_code == 200
        data = r.json()
        assert data["query"]["origin"] == "SEA"
        g = c.get("/api/search", params={"origin": "SEA", "destination": "MIA", "departure_date": DAY.isoformat()})
        assert g.status_code == 200
        assert [i["id"] for i in g.json()["outbound"]["itineraries"]] == [i["id"] for i in data["outbound"]["itineraries"]]

        bad = [
            {**body, "origin": "SEATTLE"},
            {**body, "destination": "SEA"},
            {**body, "departure_date": "2020-01-01"},
            {**body, "return_date": (DAY - timedelta(days=1)).isoformat()},
            {**body, "passengers": 0},
            {**body, "origin": "ZZZ"},
        ]
        for b in bad:
            assert c.post("/api/search", json=b).status_code == 422, b
        assert c.get("/api/search", params={"origin": "SEA", "destination": "SEA", "departure_date": DAY.isoformat()}).status_code == 422

        it = data["outbound"]["itineraries"][0]
        pax = {"given_name": "Test", "family_name": "Traveller", "born_on": "1990-01-01", "email": "t@example.com"}
        ok = c.post("/api/checkout", json={"leg_offer_ids": [l["id"] for l in it["legs"]], "passengers": [pax], "payment_method": "pm_mock_ok"})
        assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
        assert c.post("/api/checkout", json={"leg_offer_ids": ["x", "y"], "passengers": [pax], "payment_method": "pm"}).status_code == 409


def test_rank_keeps_fast_and_good_value_splits_not_just_the_cheapest():
    from app.arbitrage import rank
    engine, _ = make_engine()
    res = asyncio.run(engine.search(SearchRequest(origin="JFK", destination="DEL", departure_date=DAY)))
    its = res.outbound.itineraries
    assert its
    # Feed rank a pool where the cheapest options are all slow: the fastest must still survive.
    slow = [i.model_copy(update={"id": f"slow{n}", "net_savings": 500 - n, "total_duration_minutes": 3000,
                                 "legs": [l.model_copy(update={"flight_number": f"S{n}{k}"}) for k, l in enumerate(i.legs)]})
            for n, i in enumerate(its[:1] * 12)]
    fast = its[0].model_copy(update={"id": "fast", "net_savings": 50, "total_duration_minutes": 600})
    kept = rank(slow + [fast], per_waypoint=3, limit=5)
    assert "fast" in {i.id for i in kept}
    assert [i.net_savings for i in kept] == sorted((i.net_savings for i in kept), reverse=True)
