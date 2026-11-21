import asyncio
import json
from datetime import date

import httpx
import pytest

from app.providers.flights import CHECKED_BAGS, IgnavFlightProvider, ProviderUnavailable


def _provider(handler) -> IgnavFlightProvider:
    p = IgnavFlightProvider("test-key")
    p.client = httpx.AsyncClient(base_url=p.BASE, transport=httpx.MockTransport(handler))
    return p


def test_ignav_out_of_credit_is_an_error_not_an_empty_result():
    msg = "Free usage is exhausted."
    p = _provider(lambda req: httpx.Response(402, json={"error": {"code": "billing_required", "message": msg}}))
    with pytest.raises(ProviderUnavailable, match="exhausted"):
        asyncio.run(p.search_round_trip("DFW", "DXB", date(2026, 12, 14), date(2026, 12, 28)))
    with pytest.raises(ProviderUnavailable):
        asyncio.run(p.search("DFW", "DXB", date(2026, 12, 14)))


def test_ignav_round_trips_keep_the_cheapest_when_trimming():
    def seg(a, b, day):
        return {"departure_airport": a, "arrival_airport": b, "marketing_carrier_code": "EK",
                "flight_number": "EK1", "departure_time_local": f"2026-12-{day}T10:00",
                "arrival_time_local": f"2026-12-{day}T22:00",
                "departure_time_utc": f"2026-12-{day}T16:00:00Z", "arrival_time_utc": f"2026-12-{day}T18:00:00Z"}
    # 80 fares, most expensive first: the cheapest must survive the cut to 60.
    its = [{"ignav_id": f"x{i}", "price": {"amount": 5000 - i * 50, "currency": "USD", "status": "verified"},
            "outbound": {"carrier": "Emirates", "segments": [seg("DFW", "DXB", 14)]},
            "inbound": {"carrier": "Emirates", "segments": [seg("DXB", "DFW", 28)]}} for i in range(80)]
    p = _provider(lambda req: httpx.Response(200, json={"itineraries": its, "observed_at": "2026-11-18T10:00:00Z"}))
    fares = asyncio.run(p.search_round_trip("DFW", "DXB", date(2026, 12, 14), date(2026, 12, 28)))
    assert len(fares) == 60
    assert fares[0].price == 5000 - 79 * 50
    assert fares[0].outbound.price_verified is True
    assert fares[0].outbound.observed_at.isoformat().startswith("2026-11-18T10:00")


def test_ignav_sends_checked_bags_and_reads_bag_pricing():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        seg = {"departure_airport": "DFW", "arrival_airport": "DXB", "marketing_carrier_code": "EK",
               "flight_number": "EK222", "departure_time_local": "2026-12-14T10:00",
               "arrival_time_local": "2026-12-15T10:00", "departure_time_utc": "2026-12-14T16:00:00Z",
               "arrival_time_utc": "2026-12-15T06:00:00Z"}
        return httpx.Response(200, json={"itineraries": [{
            "ignav_id": "a", "price": {"amount": 900, "currency": "USD", "status": "unverified"},
            "outbound": {"carrier": "Emirates", "segments": [seg]},
            "baggage_pricing": {"checked_bags": 2, "carry_on_bags": 0, "status": "estimated"}}]})

    p = _provider(handler)

    async def run():
        CHECKED_BAGS.set(2)
        return await p.search("DFW", "DXB", date(2026, 12, 14), passengers=2)

    [offer] = asyncio.run(run())
    assert seen["checked_bags"] == 2
    assert offer.bag_pricing == "estimated"
    assert offer.price_verified is False


def test_ignav_keeps_every_flight_on_a_ticket():
    def seg(a, b, dep, arr, num):
        return {"departure_airport": a, "arrival_airport": b, "marketing_carrier_code": num[:2], "flight_number": num,
                "departure_time_local": dep, "arrival_time_local": arr,
                "departure_time_utc": dep + ":00Z", "arrival_time_utc": arr + ":00Z"}
    it = {"ignav_id": "x", "price": {"amount": 900, "currency": "USD"},
          "outbound": {"carrier": "Royal Jordanian", "segments": [
              seg("DXB", "AMM", "2026-12-28T06:45", "2026-12-28T10:10", "RJ611"),
              seg("AMM", "ORD", "2026-12-28T14:35", "2026-12-29T02:45", "RJ265"),
              seg("ORD", "DFW", "2026-12-29T04:45", "2026-12-29T07:25", "AA1234")]}}
    p = _provider(lambda req: httpx.Response(200, json={"itineraries": [it]}))
    [offer] = asyncio.run(p.search("DXB", "DFW", date(2026, 12, 28)))
    assert [(s.origin, s.destination, s.duration_minutes) for s in offer.segments] == [
        ("DXB", "AMM", 205), ("AMM", "ORD", 730), ("ORD", "DFW", 160)]
    assert offer.segments[2].flight_number == "AA1234"
    assert offer.via == ["AMM", "ORD"] and offer.stops == 2


def test_identical_requests_in_flight_share_one_paid_call_and_survive_a_deadline():
    from app.engine import SplicerEngine
    from app.providers.flights import MockFlightProvider

    calls = []

    class Slow(MockFlightProvider):
        async def _search(self, *a):
            calls.append(a)
            await asyncio.sleep(0.2)
            return await super()._search(*a)

    p = Slow()

    async def run():
        args = ("JFK", "LHR", date(2026, 12, 14))
        both = await asyncio.gather(p.search(*args), p.search(*args))
        assert both[0] is both[1] and len(calls) == 1          # shared, one paid request
        # A caller that gives up early gets the default; the request still finishes and is cached.
        late = await SplicerEngine._bounded(p.search("JFK", "CDG", date(2026, 12, 14)), 0.05, "timeout")
        assert late == "timeout"
        await asyncio.sleep(0.3)
        cached = await p.search("JFK", "CDG", date(2026, 12, 14))
        assert cached and len(calls) == 2                       # no second request for CDG

    asyncio.run(run())



def test_ignav_spending_limit_is_an_error_but_a_plain_rate_limit_is_not():
    limit = {"error": {"type": "billing_error", "code": "monthly_spend_limit_reached",
                       "message": "Monthly spending limit reached."}}
    p = _provider(lambda req: httpx.Response(429, json=limit))
    with pytest.raises(ProviderUnavailable, match="spending limit"):
        asyncio.run(p.search("DFW", "ISB", date(2026, 12, 15)))
    busy = _provider(lambda req: httpx.Response(429, json={"error": {"type": "rate_limit", "message": "slow down"}}))
    assert asyncio.run(busy.search("DFW", "ISB", date(2026, 12, 15))) == []
