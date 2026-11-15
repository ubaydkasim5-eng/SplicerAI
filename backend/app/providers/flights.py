"""Flight inventory providers: schedule + price search, ordering, cancellation.

MockFlightProvider is a deterministic synthetic inventory (same query -> same
flights) so the whole engine runs offline. DuffelFlightProvider talks to the
Duffel API and is selected automatically when DUFFEL_API_TOKEN is set.
"""
import hashlib
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

from .. import geo
from ..data.airports import AIRPORTS, Airport
from ..models import FlightOffer, Passenger


class BookingError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class OfferExpired(Exception):
    pass


class BookingConfirmation:
    def __init__(self, order_id: str, booking_reference: str):
        self.order_id = order_id
        self.booking_reference = booking_reference


class OfferStore:
    """Short-lived memory of offers returned by search, looked up again at checkout."""

    def __init__(self, ttl_seconds: int):
        self.ttl = ttl_seconds
        self._items: Dict[str, Tuple[float, FlightOffer, dict]] = {}

    def put(self, offer: FlightOffer, extra: Optional[dict] = None) -> None:
        self._items[offer.id] = (time.monotonic() + self.ttl, offer, extra or {})

    def get(self, offer_id: str) -> Tuple[FlightOffer, dict]:
        item = self._items.get(offer_id)
        if not item or item[0] < time.monotonic():
            self._items.pop(offer_id, None)
            raise OfferExpired(offer_id)
        return item[1], item[2]

    def prune(self) -> None:
        now = time.monotonic()
        for k in [k for k, v in self._items.items() if v[0] < now]:
            del self._items[k]


class FlightProvider:
    name = "base"

    def __init__(self, offer_ttl_seconds: int = 1800, cache_ttl_seconds: int = 300):
        self.offers = OfferStore(offer_ttl_seconds)
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[tuple, Tuple[float, List[FlightOffer]]] = {}

    async def search(
        self, origin: str, destination: str, on: date, passengers: int = 1, max_connections: int = 0
    ) -> List[FlightOffer]:
        """Cached single-ticket offers for one direction on one local departure date."""
        key = (origin, destination, on, passengers, max_connections)
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        offers = await self._search(origin, destination, on, passengers, max_connections)
        self._cache[key] = (time.monotonic() + self._cache_ttl, offers)
        if len(self._cache) > 5000:
            self._cache.clear()
            self.offers.prune()
        return offers

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        raise NotImplementedError

    async def book(self, offer_id: str, passengers: List[Passenger]) -> BookingConfirmation:
        raise NotImplementedError

    async def cancel(self, order_id: str) -> None:
        raise NotImplementedError

    async def aclose(self) -> None:
        pass


# --------------------------------------------------------------------------- mock

def _hash(*parts) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:8], "big")


def _unit(*parts) -> float:
    return _hash(*parts) / 2 ** 64


def _local(dt_utc: datetime, tz: str) -> str:
    return dt_utc.astimezone(ZoneInfo(tz)).replace(tzinfo=None).isoformat(timespec="minutes")


# Invented carriers: mock data must never look like a real airline's fares.
_CARRIERS = [
    ("XN", "Northwind Air", 1.00),
    ("XM", "Meridian Airways", 1.05),
    ("XP", "Polar Atlantic", 0.97),
    ("XS", "Skylark", 0.92),
    ("XL", "Lowfare Express", 0.74),
    ("XJ", "Jetstream Blue", 0.80),
]


class MockFlightProvider(FlightProvider):
    name = "mock"

    def __init__(self, airports: Optional[Dict[str, Airport]] = None, **kw):
        super().__init__(**kw)
        self.airports = airports or AIRPORTS
        self.fail_offer_ids: set = set()        # test hook: booking these raises
        self.fail_cancel_order_ids: set = set()  # test hook: cancelling these raises
        self.orders: Dict[str, str] = {}        # order_id -> confirmed | cancelled

    @staticmethod
    def has_nonstop(a: Airport, b: Airport, dist: float) -> bool:
        if dist < 200 or dist > 15500:
            return False
        lo, hi = sorted((a.iata, b.iata))
        u = _unit("route", lo, hi)
        tiers = tuple(sorted((a.tier, b.tier)))
        if tiers == (1, 1):
            return True
        if tiers == (1, 2):
            return dist < 9000 or u < 0.6
        if tiers == (1, 3):
            return dist < 7000 and u < 0.75
        if tiers == (2, 2):
            return dist < 5000 and u < 0.8
        if tiers == (2, 3):
            return dist < 3500 and u < 0.6
        return dist < 2500 and u < 0.35

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        a, b = self.airports.get(origin), self.airports.get(destination)
        if not a or not b or a.iata == b.iata:
            return []
        dist = geo.haversine_km(a.point, b.point)
        lo, hi = sorted((origin, destination))
        weekend = 1.08 if on.weekday() >= 4 else 1.0
        offers: List[FlightOffer] = []

        if self.has_nonstop(a, b, dist):
            route_mult = 0.6 + 1.0 * _unit("route-price", lo, hi)
            count = 2 + _hash("freq", lo, hi) % (4 if 1 in (a.tier, b.tier) else 2)
            for i in range(count):
                code, cname, cmult = _CARRIERS[_hash("carrier", origin, destination, i) % len(_CARRIERS)]
                per_pax = (35 + 0.085 * dist) * route_mult * cmult * weekend
                per_pax *= 0.85 + 0.5 * _unit("fare", origin, destination, on, i)
                offers.append(self._make(a, b, on, i, code, cname, dist, 0, per_pax, passengers))
        elif max_connections >= 1 and dist >= 200:
            # No nonstop: the single-ticket baseline is a carrier-sold one-stop fare.
            for i in range(2):
                code, cname, cmult = _CARRIERS[_hash("carrier", origin, destination, i) % 4]
                per_pax = (70 + 0.095 * dist) * cmult * weekend
                per_pax *= 0.9 + 0.7 * _unit("fare1", origin, destination, on, i)
                offers.append(self._make(a, b, on, i, code, cname, dist, 1, per_pax, passengers))

        for o in offers:
            self.offers.put(o)
        offers.sort(key=lambda o: o.price_cents)
        return offers

    def _make(self, a, b, on, i, code, cname, dist, stops, per_pax, passengers) -> FlightOffer:
        minute = 300 + (_hash("dep", a.iata, b.iata, i) % 204) * 5       # 05:00 .. 21:55 local
        depart_local = datetime(on.year, on.month, on.day, tzinfo=ZoneInfo(a.tz)) + timedelta(minutes=minute)
        duration = int(dist / 830 * 60) + 35 + (150 if stops else 0)
        dep = depart_local.astimezone(timezone.utc)
        arr = dep + timedelta(minutes=duration)
        number = 100 + _hash("num", a.iata, b.iata, i) % 8900
        return FlightOffer(
            id=f"mock_{a.iata}{b.iata}_{on.isoformat()}_{i}_{stops}_{passengers}",
            origin=a.iata,
            destination=b.iata,
            carrier_code=code,
            carrier_name=cname,
            flight_number=f"{code}{number}",
            departs_at=dep,
            arrives_at=arr,
            departs_local=_local(dep, a.tz),
            arrives_local=_local(arr, b.tz),
            duration_minutes=duration,
            stops=stops,
            price_cents=int(round(per_pax * 100)) * passengers,
            currency="USD",
            source=self.name,
        )

    async def book(self, offer_id: str, passengers: List[Passenger]) -> BookingConfirmation:
        self.offers.get(offer_id)  # raises OfferExpired
        if offer_id in self.fail_offer_ids:
            raise BookingError("Airline rejected the order: fare no longer available")
        order_id = "ord_mock_" + hashlib.sha1(f"{offer_id}{time.time_ns()}".encode()).hexdigest()[:14]
        self.orders[order_id] = "confirmed"
        ref = hashlib.sha1(order_id.encode()).hexdigest()[:6].upper()
        return BookingConfirmation(order_id, ref)

    async def cancel(self, order_id: str) -> None:
        if order_id in self.fail_cancel_order_ids:
            raise BookingError("Cancellation rejected by airline")
        self.orders[order_id] = "cancelled"


# --------------------------------------------------------------------------- duffel

class DuffelFlightProvider(FlightProvider):
    """Duffel API adapter (https://duffel.com/docs/api).

    Orders are paid from the Duffel balance; the traveller is charged separately
    through the payment gateway. Not exercised by the test-suite: verify against a
    duffel_test_ token before going live.
    """

    name = "duffel"
    BASE = "https://api.duffel.com"

    def __init__(self, token: str, **kw):
        super().__init__(**kw)
        self.client = httpx.AsyncClient(
            base_url=self.BASE,
            timeout=40.0,
            headers={
                "Authorization": f"Bearer {token}",
                "Duffel-Version": "v2",
                "Accept": "application/json",
            },
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        body = {
            "data": {
                "slices": [{"origin": origin, "destination": destination, "departure_date": on.isoformat()}],
                "passengers": [{"type": "adult"} for _ in range(passengers)],
                "cabin_class": "economy",
                "max_connections": max_connections,
            }
        }
        try:
            r = await self.client.post(
                "/air/offer_requests", params={"return_offers": "true", "supplier_timeout": 15000}, json=body
            )
            r.raise_for_status()
        except httpx.HTTPError:
            return []  # one dead route must not sink the whole corridor search
        data = r.json()["data"]
        pax_ids = [p["id"] for p in data.get("passengers", [])]
        offers: List[FlightOffer] = []
        for raw in data.get("offers", []):
            offer = self._parse(raw)
            if offer:
                offers.append(offer)
                self.offers.put(offer, {"passenger_ids": pax_ids})
        offers.sort(key=lambda o: o.price_cents)
        return offers[:40]

    @staticmethod
    def _to_utc(local_iso: str, tz: Optional[str]) -> datetime:
        naive = datetime.fromisoformat(local_iso)
        return naive.replace(tzinfo=ZoneInfo(tz or "UTC")).astimezone(timezone.utc)

    def _parse(self, raw: dict) -> Optional[FlightOffer]:
        try:
            segs = raw["slices"][0]["segments"]
            first, last = segs[0], segs[-1]
            dep = self._to_utc(first["departing_at"], first["origin"].get("time_zone"))
            arr = self._to_utc(last["arriving_at"], last["destination"].get("time_zone"))
            carrier = first["marketing_carrier"]
            return FlightOffer(
                id=raw["id"],
                origin=first["origin"]["iata_code"],
                destination=last["destination"]["iata_code"],
                carrier_code=carrier["iata_code"],
                carrier_name=carrier["name"],
                flight_number=f'{carrier["iata_code"]}{first["marketing_carrier_flight_number"]}',
                departs_at=dep,
                arrives_at=arr,
                departs_local=first["departing_at"][:16],
                arrives_local=last["arriving_at"][:16],
                duration_minutes=int((arr - dep).total_seconds() // 60),
                stops=len(segs) - 1,
                price_cents=int(round(float(raw["total_amount"]) * 100)),
                currency=raw["total_currency"],
                source=self.name,
            )
        except (KeyError, IndexError, ValueError, TypeError):
            return None

    async def book(self, offer_id: str, passengers: List[Passenger]) -> BookingConfirmation:
        offer, extra = self.offers.get(offer_id)
        pax_ids = extra.get("passenger_ids", [])
        if len(pax_ids) != len(passengers):
            raise BookingError("Passenger count does not match the searched offer")
        body = {
            "data": {
                "type": "instant",
                "selected_offers": [offer_id],
                "passengers": [
                    {
                        "id": pid,
                        "given_name": p.given_name,
                        "family_name": p.family_name,
                        "born_on": p.born_on.isoformat(),
                        "email": p.email,
                        "phone_number": p.phone_number,
                        "title": p.title,
                        "gender": p.gender,
                    }
                    for pid, p in zip(pax_ids, passengers)
                ],
                "payments": [
                    {"type": "balance", "amount": f"{offer.price_cents / 100:.2f}", "currency": offer.currency}
                ],
            }
        }
        try:
            r = await self.client.post("/air/orders", json=body)
        except httpx.TransportError as e:
            # Ambiguous: the order may or may not exist. Never auto-retry an order create.
            raise BookingError(f"Network error creating order: {e}", retryable=False)
        if r.status_code >= 500:
            raise BookingError(f"Duffel error {r.status_code}", retryable=False)
        if r.status_code >= 400:
            errs = r.json().get("errors", [{}])
            raise BookingError(errs[0].get("message", f"Order rejected ({r.status_code})"))
        d = r.json()["data"]
        return BookingConfirmation(d["id"], d.get("booking_reference", ""))

    async def cancel(self, order_id: str) -> None:
        try:
            r = await self.client.post("/air/order_cancellations", json={"data": {"order_id": order_id}})
            r.raise_for_status()
            cid = r.json()["data"]["id"]
            r = await self.client.post(f"/air/order_cancellations/{cid}/actions/confirm")
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise BookingError(f"Cancellation failed: {e}")
