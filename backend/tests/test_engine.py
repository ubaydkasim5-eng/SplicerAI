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
from app.models import CheckoutRequest, CheckoutStatus, FlightOffer, Passenger, RiskLevel, SearchRequest
from app.providers.flights import MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider, MockPaymentGateway
from app.waypoints import InMemoryWaypointRepository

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


def test_bbox_prefilter_never_drops_a_valid_waypoint():
    from app.waypoints import rank_candidates
    repo = InMemoryWaypointRepository(S)
    for o, d in [("JFK", "DEL"), ("LAX", "SYD"), ("SFO", "LHR"), ("AKL", "SCL"), ("HND", "SEA"), ("LIS", "WAW")]:
        a, b = AIRPORTS[o], AIRPORTS[d]
        full = rank_candidates(a, b, AIRPORTS.values(), S)
        assert repo.find_waypoints(a, b) == full, (o, d)


# ---- Module C ----

def test_matching_rules():
    leg1 = [offer("a", "AAA", "HUB", 0, dur=120)]        # lands at T0+120
    leg2 = [
        offer("before", "HUB", "BBB", 60),               # departs before landing
        offer("under_mct", "HUB", "BBB", 120 + 90),      # 90 < 120 MCT
        offer("no_buffer", "HUB", "BBB", 120 + 125),     # MCT met, safety buffer not
        offer("ok", "HUB", "BBB", 120 + 135),            # exactly MCT + 15
        offer("too_long", "HUB", "BBB", 120 + 601),
        offer("eur", "HUB", "BBB", 120 + 200, cur="EUR"),
    ]
    got = match_connections(leg1, leg2, 120, S)
    assert [c.leg2.id for c in got] == ["ok"]
    assert got[0].layover_minutes == 135 and got[0].buffer_minutes == 15


def test_stopover_mode_requires_long_layover():
    leg1 = [offer("a", "AAA", "HUB", 0, dur=120)]
    leg2 = [offer("short", "HUB", "BBB", 120 + 200), offer("long", "HUB", "BBB", 120 + 24 * 60)]
    assert [c.leg2.id for c in match_connections(leg1, leg2, 120, S, stopover_mode=True)] == ["long"]
    assert [c.leg2.id for c in match_connections(leg1, leg2, 120, S)] == ["short"]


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
    return SplicerEngine(S, InMemoryWaypointRepository(S), flights, MockOnTimeProvider(), MockInsuranceProvider()), flights


def test_search_arithmetic_and_ordering():
    engine, _ = make_engine()
    found_any = False
    for o, d in [("JFK", "DEL"), ("SEA", "MIA"), ("LAX", "SYD"), ("BOS", "ATH")]:
        res = asyncio.run(engine.search(SearchRequest(origin=o, destination=d, departure_date=DAY)))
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
            assert it.layover_minutes <= S.max_layover
            per_hub[it.waypoint.iata] = per_hub.get(it.waypoint.iata, 0) + 1
        assert all(n <= S.max_itineraries_per_waypoint for n in per_hub.values())
    assert found_any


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
