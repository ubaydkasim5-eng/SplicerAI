"""Flight inventory providers: schedule + price search, ordering, cancellation.

MockFlightProvider is a deterministic synthetic inventory (same query -> same
flights) so the whole engine runs offline. DuffelFlightProvider talks to the
Duffel API and is selected automatically when DUFFEL_API_TOKEN is set.
"""
import asyncio
from dataclasses import dataclass
import contextvars
import os
import hashlib
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

from .. import geo
from ..data.airports import AIRPORTS, Airport
from ..models import Carrier, FlightOffer, Passenger, Segment, SellerOffer, TripFare


# Paid live searches made inside the current search (engine sets a fresh list per direction).
REQUEST_COUNTER: contextvars.ContextVar = contextvars.ContextVar("splicer_requests", default=None)
# Checked bags for the whole party (0 = no preference). Set once per search, read by providers.
CHECKED_BAGS: contextvars.ContextVar = contextvars.ContextVar("splicer_checked_bags", default=0)
MOCK_BAG_USD = 45   # simulated checked-bag fee per traveller per ticket


@dataclass(frozen=True)
class DateFare:
    """One cell of a fare calendar: the cheapest regular fare for a departure (and return) date."""
    departure_date: date
    return_date: Optional[date]
    price_cents: Optional[int]      # None = checked, no fare found
    currency: str = "USD"


class ProviderUnavailable(Exception):
    """The price source refused every search (billing, bad key): no result would be honest."""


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

    def put(self, offer: FlightOffer, extra: Optional[dict] = None, key: Optional[str] = None) -> None:
        self._items[key or offer.id] = (time.monotonic() + self.ttl, offer, extra or {})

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
        # Called with (offers, date, passengers) after every live search: feeds fare memory.
        self.observer: Optional[Callable[[List[FlightOffer], date, int], None]] = None
        self.total_requests = 0
        # Requests in flight, by cache key: identical questions asked at the same time share one
        # paid request. Callers await a shield, so a caller giving up (deadline) never cancels it:
        # the answer still lands in the cache for the next search.
        self._inflight: Dict[tuple, "asyncio.Future"] = {}

    async def _shared(self, key: tuple, make):
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(make())
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        return await asyncio.shield(task)

    async def search(
        self, origin: str, destination: str, on: date, passengers: int = 1, max_connections: int = 0
    ) -> List[FlightOffer]:
        """Cached single-ticket offers for one direction on one local departure date."""
        key = (origin, destination, on, passengers, max_connections, CHECKED_BAGS.get())
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if key not in self._inflight:
            self.total_requests += 1
            counter = REQUEST_COUNTER.get()
            if counter is not None:
                counter[0] += 1

        async def fetch():
            offers = await self._search(origin, destination, on, passengers, max_connections)
            if self.observer and offers:
                try:
                    self.observer(offers, on, passengers)
                except Exception:  # memory is best-effort; never fail a search over it
                    pass
            self._cache[key] = (time.monotonic() + self._cache_ttl, offers)
            if len(self._cache) > 5000:
                self._cache.clear()
                self.offers.prune()
            return offers

        return await self._shared(key, fetch)

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        raise NotImplementedError

    async def search_round_trip(
        self, origin: str, destination: str, out: date, back: date, passengers: int = 1, max_connections: int = 1
    ) -> List[TripFare]:
        """Cached regular round-trip tickets, cheapest first. [] if the provider has none."""
        key = ("rt", origin, destination, out, back, passengers, max_connections, CHECKED_BAGS.get())
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if not self.supports_round_trip:
            return []
        if key not in self._inflight:
            self.total_requests += 1
            counter = REQUEST_COUNTER.get()
            if counter is not None:
                counter[0] += 1

        async def fetch():
            fares = await self._search_round_trip(origin, destination, out, back, passengers, max_connections)
            fares.sort(key=lambda f: f.price_cents)
            self._cache[key] = (time.monotonic() + self._cache_ttl, fares)
            return fares

        return await self._shared(key, fetch)

    supports_round_trip = False

    async def _search_round_trip(self, origin, destination, out, back, passengers, max_connections) -> List[TripFare]:
        return []

    async def cheapest_dates(
        self, origin: str, destination: str, start: date, end: date, stay_days: Optional[int] = None,
        passengers: int = 1, max_connections: int = 1,
    ) -> List[DateFare]:
        """Cheapest regular fare for each departure date in [start, end] (round trip when stay_days
        is set: return = departure + stay_days). One paid request for the whole window."""
        key = ("cal", origin, destination, start, end, stay_days, passengers, max_connections, CHECKED_BAGS.get())
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if not self.supports_calendar:
            return []
        if key not in self._inflight:
            self.total_requests += 1
            counter = REQUEST_COUNTER.get()
            if counter is not None:
                counter[0] += 1

        async def fetch():
            rows = await self._cheapest_dates(origin, destination, start, end, stay_days, passengers, max_connections)
            self._cache[key] = (time.monotonic() + self._cache_ttl, rows)
            return rows

        return await self._shared(key, fetch)

    supports_calendar = False

    async def _cheapest_dates(self, origin, destination, start, end, stay_days, passengers, max_connections):
        return []

    SELLER_TTL = 600   # seller prices move: re-ask after 10 minutes

    async def seller_prices(self, offer_id: str) -> List[SellerOffer]:
        """Every seller's price for one ticket (airline and travel agencies), cheapest first.

        One paid request per ticket, cached and shared, so the booking links that follow cost
        nothing extra. Raises OfferExpired when the ticket is no longer remembered.
        """
        offer, extra = self.offers.get(offer_id)
        key = ("sellers", offer_id)
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if not self.supports_sellers:
            return []
        if key not in self._inflight:
            self.total_requests += 1

        async def fetch():
            rows = await self._seller_prices(offer, extra)
            rows.sort(key=lambda r: (r.price is None, r.price or 0, r.kind != "airline", r.name))
            self._cache[key] = (time.monotonic() + self.SELLER_TTL, rows)
            return rows

        return await self._shared(key, fetch)

    supports_sellers = False

    async def _seller_prices(self, offer: FlightOffer, extra: dict) -> List[SellerOffer]:
        return []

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


def _parse_utc(text) -> Optional[datetime]:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _carriers(pairs) -> List[Carrier]:
    """Distinct airlines in flight order; a later name fills in a missing one."""
    out: dict = {}
    for code, name in pairs:
        if not code:
            continue
        code = str(code).upper()
        if code not in out or (out[code] == code and name):
            out[code] = name or out.get(code) or code
    return [Carrier(code=c, name=n) for c, n in out.items()]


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
        # Dev aid: simulate live-API latency per request so loading screens can be seen and tested.
        self.delay = int(os.environ.get("SPLICER_MOCK_DELAY_MS", "0")) / 1000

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

    @staticmethod
    def daily_flights(a: Airport, b: Airport, dist: float) -> int:
        if not MockFlightProvider.has_nonstop(a, b, dist):
            return 0
        lo, hi = sorted((a.iata, b.iata))
        return 2 + _hash("freq", lo, hi) % (4 if 1 in (a.tier, b.tier) else 2)

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        if self.delay:
            await asyncio.sleep(self.delay)
        a, b = self.airports.get(origin), self.airports.get(destination)
        if not a or not b or a.iata == b.iata:
            return []
        dist = geo.haversine_km(a.point, b.point)
        lo, hi = sorted((origin, destination))
        weekend = 1.08 if on.weekday() >= 4 else 1.0
        offers: List[FlightOffer] = []

        count = self.daily_flights(a, b, dist)
        if count:
            route_mult = 0.6 + 1.0 * _unit("route-price", lo, hi)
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

    supports_round_trip = True

    async def _search_round_trip(self, origin, destination, out, back, passengers, max_connections) -> List[TripFare]:
        # One request's worth of latency, like a real round-trip search.
        there, home = await asyncio.gather(self._search(origin, destination, out, passengers, max_connections),
                                           self._search(destination, origin, back, passengers, max_connections))
        if not there or not home:
            return []
        lo, hi = sorted((origin, destination))
        fares = []
        for i, (o, b) in enumerate(zip(there[:2], home[:2])):
            # 0.70-1.00 of the two one-ways: airlines usually discount the return.
            factor = 0.70 + 0.30 * _unit("rt", lo, hi, out, back, i)
            fare = TripFare(
                id=f"rt_{o.id}_{b.id}", price_cents=int((o.price_cents + b.price_cents) * factor),
                currency=o.currency, outbound=o, inbound=b, source=self.name,
            )
            # Remembered as one ticket at the round-trip price, so its sellers can be checked.
            self.offers.put(o.model_copy(update={"price_cents": fare.price_cents}), key=fare.id)
            fares.append(fare)
        return fares

    supports_calendar = True

    async def _cheapest_dates(self, origin, destination, start, end, stay_days, passengers, max_connections):
        if self.delay:
            await asyncio.sleep(self.delay)
        delay, self.delay = self.delay, 0          # one request's latency for the whole window
        try:
            out = []
            d = start
            while d <= end:
                there = await self._search(origin, destination, d, passengers, max_connections)
                ret = d + timedelta(days=stay_days) if stay_days is not None else None
                price = min((o.price_cents for o in there), default=None)
                if ret is not None and price is not None:
                    home = await self._search(destination, origin, ret, passengers, max_connections)
                    back = min((o.price_cents for o in home), default=None)
                    lo, hi = sorted((origin, destination))
                    # Same 0.70-1.00 round-trip discount the mock applies elsewhere.
                    price = None if back is None else int((price + back) * (0.70 + 0.30 * _unit("rt", lo, hi, d, ret, 0)))
                out.append(DateFare(d, ret, price, "USD"))
                d += timedelta(days=1)
            return out
        finally:
            self.delay = delay

    _MOCK_HUBS = ["ORD", "DFW", "ATL", "DEN", "LHR", "FRA", "AMS", "IST", "DXB", "DOH", "SIN", "HKG"]

    @classmethod
    def _mock_segments(cls, a, b, dep, arr, code, number, stops):
        """Segments for a simulated ticket; a one-stop ticket connects at the best-placed big hub."""
        if not stops:
            return [Segment(flight_number=f"{code}{number}", carrier_code=code, origin=a.iata, destination=b.iata,
                            departs_at=dep, arrives_at=arr, departs_local=_local(dep, a.tz),
                            arrives_local=_local(arr, b.tz),
                            duration_minutes=int((arr - dep).total_seconds() // 60))], []
        hubs = [AIRPORTS[h] for h in cls._MOCK_HUBS if h in AIRPORTS and h not in (a.iata, b.iata)]
        if not hubs:
            return [], []
        h = min(hubs, key=lambda x: geo.haversine_km(a.point, x.point) + geo.haversine_km(x.point, b.point))
        d1, d2 = geo.haversine_km(a.point, h.point), geo.haversine_km(h.point, b.point)
        flying = (arr - dep).total_seconds() / 60 - 150
        m1 = max(45, int(flying * d1 / (d1 + d2 or 1)))
        land = dep + timedelta(minutes=m1)
        leave = land + timedelta(minutes=150)
        return [
            Segment(flight_number=f"{code}{number}", carrier_code=code, origin=a.iata, destination=h.iata,
                    departs_at=dep, arrives_at=land, departs_local=_local(dep, a.tz), arrives_local=_local(land, h.tz),
                    duration_minutes=m1),
            Segment(flight_number=f"{code}{number + 1}", carrier_code=code, origin=h.iata, destination=b.iata,
                    departs_at=leave, arrives_at=arr, departs_local=_local(leave, h.tz),
                    arrives_local=_local(arr, b.tz), duration_minutes=int((arr - leave).total_seconds() // 60)),
        ], [h.iata]

    def _make(self, a, b, on, i, code, cname, dist, stops, per_pax, passengers) -> FlightOffer:
        minute = 300 + (_hash("dep", a.iata, b.iata, i) % 204) * 5       # 05:00 .. 21:55 local
        depart_local = datetime(on.year, on.month, on.day, tzinfo=ZoneInfo(a.tz)) + timedelta(minutes=minute)
        duration = int(dist / 830 * 60) + 35 + (150 if stops else 0)
        dep = depart_local.astimezone(timezone.utc)
        arr = dep + timedelta(minutes=duration)
        number = 100 + _hash("num", a.iata, b.iata, i) % 8900
        segments, via = self._mock_segments(a, b, dep, arr, code, number, stops)
        return FlightOffer(
            id=f"mock_{a.iata}{b.iata}_{on.isoformat()}_{i}_{stops}_{passengers}",
            origin=a.iata,
            destination=b.iata,
            carrier_code=code,
            carrier_name=cname,
            carriers=[Carrier(code=code, name=cname)],
            flight_number=f"{code}{number}",
            departs_at=dep,
            arrives_at=arr,
            departs_local=_local(dep, a.tz),
            arrives_local=_local(arr, b.tz),
            duration_minutes=duration,
            stops=stops,
            via=via,
            segments=segments,
            price_cents=int(round((per_pax + (MOCK_BAG_USD if CHECKED_BAGS.get() else 0)) * 100)) * passengers,
            bag_pricing="estimated" if CHECKED_BAGS.get() else None,
            price_verified=True,
            observed_at=datetime.now(timezone.utc),
            currency="USD",
            source=self.name,
        )

    supports_sellers = True
    _SELLERS = ["Trip.com", "Kiwi.com", "Mytrip", "Gotogate", "Expedia", "Priceline"]

    async def _seller_prices(self, offer: FlightOffer, extra: dict) -> List[SellerOffer]:
        """Simulated shops: the airline near the search price, and agencies from 12% under to 6% over."""
        if self.delay:
            await asyncio.sleep(self.delay)
        from ..links import departure_date, search_links
        url = next((l["url"] if isinstance(l, dict) else l.url for l in search_links(offer, departure_date(offer))),
                   "https://www.google.com/travel/flights")
        base = offer.price_cents / 100
        rows = [SellerOffer(name=offer.carrier_name, kind="airline", currency=offer.currency, url=url, exact=False,
                            price=round(base * (1 + 0.03 * _unit("air", offer.id)), 2))]
        n = 2 + _hash("n", offer.id) % 3
        start = _hash("pick", offer.id) % len(self._SELLERS)
        for i in range(n):
            name = self._SELLERS[(start + i) % len(self._SELLERS)]
            rows.append(SellerOffer(name=name, kind="third_party", currency=offer.currency, url=url, exact=False,
                                    price=round(base * (0.88 + 0.18 * _unit("ota", offer.id, name)), 2)))
        return rows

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
            checked = None
            try:
                bags = first["passengers"][0].get("baggages") or []
                checked = sum(b.get("quantity", 0) for b in bags if b.get("type") == "checked")
            except (KeyError, IndexError, TypeError, AttributeError):
                pass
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
                checked_bags=checked,
                via=[s["destination"]["iata_code"] for s in segs[:-1]],
                segments=[
                    Segment(
                        flight_number=f'{s["marketing_carrier"]["iata_code"]}{s["marketing_carrier_flight_number"]}',
                        carrier_code=s["marketing_carrier"]["iata_code"],
                        origin=s["origin"]["iata_code"], destination=s["destination"]["iata_code"],
                        departs_at=self._to_utc(s["departing_at"], s["origin"].get("time_zone")),
                        arrives_at=self._to_utc(s["arriving_at"], s["destination"].get("time_zone")),
                        departs_local=s["departing_at"][:16], arrives_local=s["arriving_at"][:16],
                        duration_minutes=int((self._to_utc(s["arriving_at"], s["destination"].get("time_zone"))
                                              - self._to_utc(s["departing_at"], s["origin"].get("time_zone")))
                                             .total_seconds() // 60),
                    )
                    for s in segs
                ],
                carriers=_carriers((s["marketing_carrier"]["iata_code"], s["marketing_carrier"].get("name"))
                                   for s in segs),
                observed_at=datetime.now(timezone.utc),
                final_flight=(f'{last["marketing_carrier"]["iata_code"]}{last["marketing_carrier_flight_number"]}'
                              if len(segs) > 1 else None),
                final_departs_local=last["departing_at"][:16] if len(segs) > 1 else None,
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


# --------------------------------------------------------------------------- ignav

class IgnavFlightProvider(FlightProvider):
    """Ignav fares API (https://ignav.com/docs): live consumer fares + booking links.

    Search and link-out only - it cannot issue tickets, which is exactly the
    launch model (fee to unlock, traveller books each leg on the airline/OTA).
    Not exercised by the test-suite: verify with a real key before relying on it.
    """

    name = "ignav"
    BASE = "https://ignav.com"

    def __init__(self, api_key: str, market: str = "US", **kw):
        super().__init__(**kw)
        self.market = market
        self.client = httpx.AsyncClient(
            base_url=self.BASE, timeout=40.0,
            headers={"X-Api-Key": api_key, "Content-Type": "application/json"},
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    def _check_account(self, r: "httpx.Response") -> None:
        """Out of credit, over the spending limit, or a bad key fails every search: say so instead
        of showing no flights. (A plain rate limit, 429 without a billing error, is left as a miss.)"""
        if r.status_code not in (401, 402, 403, 429):
            return
        try:
            err = r.json().get("error", {}) or {}
        except ValueError:
            err = {}
        if r.status_code == 429 and err.get("type") != "billing_error":
            return
        raise ProviderUnavailable(err.get("message") or f"Ignav refused the request ({r.status_code})")

    async def _search(self, origin, destination, on, passengers, max_connections) -> List[FlightOffer]:
        body = {
            "origin": origin, "destination": destination, "departure_date": on.isoformat(),
            "adults": passengers, "cabin_class": "economy", "max_stops": max_connections, "market": self.market,
        }
        if CHECKED_BAGS.get():
            body["checked_bags"] = CHECKED_BAGS.get()
        try:
            r = await self.client.post("/api/fares/one-way", json=body)
            self._check_account(r)
            r.raise_for_status()
        except httpx.HTTPError:
            return []
        offers: List[FlightOffer] = []
        data = r.json()
        for raw in data.get("itineraries", []):
            raw = {**raw, "_observed_at": data.get("observed_at")}
            offer = self._parse(raw, origin, destination)
            if offer:
                offers.append(offer)
                self.offers.put(offer, {"ignav_id": raw.get("ignav_id"), "departure_date": on.isoformat(),
                                        "adults": passengers})
        offers.sort(key=lambda o: o.price_cents)
        return offers[:100]

    @staticmethod
    def _when(seg: dict, side: str) -> datetime:
        utc = seg.get(f"{side}_time_utc")
        if utc:
            dt = datetime.fromisoformat(utc.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        local = datetime.fromisoformat(seg[f"{side}_time_local"])
        if local.tzinfo:
            return local.astimezone(timezone.utc)
        tz = seg.get(f"{side}_timezone")
        ap = AIRPORTS.get(seg.get(f"{side}_airport", ""))
        return local.replace(tzinfo=ZoneInfo(tz or (ap.tz if ap else "UTC"))).astimezone(timezone.utc)

    def _segments(self, segs: List[dict]) -> List[Segment]:
        out = []
        for s in segs:
            try:
                d, a = self._when(s, "departure"), self._when(s, "arrival")
                c = s.get("marketing_carrier_code") or ""
                n = s.get("flight_number") or ""
                out.append(Segment(
                    flight_number=n if not c or n.startswith(c) else f"{c}{n}", carrier_code=c,
                    origin=s["departure_airport"], destination=s["arrival_airport"], departs_at=d, arrives_at=a,
                    departs_local=str(s.get("departure_time_local", ""))[:16],
                    arrives_local=str(s.get("arrival_time_local", ""))[:16],
                    duration_minutes=int(s.get("duration_minutes") or (a - d).total_seconds() // 60),
                ))
            except (KeyError, ValueError, TypeError):
                return []
        return out

    def _parse(self, raw: dict, origin: str, destination: str) -> Optional[FlightOffer]:
        try:
            leg = raw["outbound"]
            segs = leg["segments"]
            first, last = segs[0], segs[-1]
            dep, arr = self._when(first, "departure"), self._when(last, "arrival")
            code = first.get("marketing_carrier_code") or (leg.get("carrier") or "??")[:2]
            number = first.get("flight_number") or ""
            price = raw["price"]
            bags = raw.get("bags") or {}
            return FlightOffer(
                id="ig_" + hashlib.sha1(str(raw["ignav_id"]).encode()).hexdigest()[:20],
                origin=first.get("departure_airport") or origin,
                destination=last.get("arrival_airport") or destination,
                carrier_code=code,
                carrier_name=leg.get("carrier") or first.get("operating_carrier_name") or code,
                flight_number=number if number.startswith(code) else f"{code}{number}",
                departs_at=dep,
                arrives_at=arr,
                departs_local=str(first.get("departure_time_local", ""))[:16],
                arrives_local=str(last.get("arrival_time_local", ""))[:16],
                duration_minutes=int((arr - dep).total_seconds() // 60),
                stops=len(segs) - 1,
                price_cents=int(round(float(price["amount"]) * 100)),
                currency=price.get("currency", "USD"),
                source=self.name,
                checked_bags=bags.get("checked"),
                bag_pricing=(raw.get("baggage_pricing") or {}).get("status") if CHECKED_BAGS.get() else None,
                price_verified=None if not price.get("status") else price.get("status") == "verified",
                observed_at=_parse_utc(raw.get("_observed_at")),
                final_flight=(lambda c, n: (n if n.startswith(c) else f"{c}{n}") if c and n else None)(
                    last.get("marketing_carrier_code") or "", last.get("flight_number") or "") if len(segs) > 1 else None,
                final_departs_local=str(last.get("departure_time_local", ""))[:16] if len(segs) > 1 else None,
                via=[s["arrival_airport"] for s in segs[:-1] if s.get("arrival_airport")],
                segments=self._segments(segs),
                carriers=_carriers([(code, (leg.get("carrier") or "").split(",")[0].strip() or None)] + [
                    (s.get("marketing_carrier_code"),
                     s.get("marketing_carrier_name")
                     or (s.get("operating_carrier_name")
                         if s.get("operating_carrier_code") == s.get("marketing_carrier_code") else None))
                    for s in segs]),
            )
        except (KeyError, IndexError, ValueError, TypeError):
            return None

    supports_round_trip = True

    async def _search_round_trip(self, origin, destination, out, back, passengers, max_connections) -> List[TripFare]:
        body = {
            "origin": origin, "destination": destination, "departure_date": out.isoformat(),
            "return_date": back.isoformat(), "adults": passengers, "cabin_class": "economy",
            "max_stops": max_connections, "market": self.market,
        }
        if CHECKED_BAGS.get():
            body["checked_bags"] = CHECKED_BAGS.get()
        try:
            r = await self.client.post("/api/fares/round-trip", json=body)
            self._check_account(r)
            r.raise_for_status()
        except httpx.HTTPError:
            return []
        fares: List[TripFare] = []
        data = r.json()
        for raw in data.get("itineraries", []):
            if not raw.get("inbound"):
                continue
            raw = {**raw, "_observed_at": data.get("observed_at")}
            there = self._parse(raw, origin, destination)
            home = self._parse({**raw, "outbound": raw["inbound"], "ignav_id": f'{raw.get("ignav_id")}-in'},
                               destination, origin)
            if there and home:
                fare = TripFare(
                    id="igrt_" + hashlib.sha1(str(raw["ignav_id"]).encode()).hexdigest()[:20],
                    price_cents=there.price_cents, currency=there.currency,
                    outbound=there, inbound=home, source=self.name,
                )
                self.offers.put(there, {"ignav_id": raw.get("ignav_id"), "adults": passengers}, key=fare.id)
                fares.append(fare)
        fares.sort(key=lambda f: f.price_cents)     # cheapest first, before trimming
        return fares[:60]

    supports_calendar = True

    async def _cheapest_dates(self, origin, destination, start, end, stay_days, passengers, max_connections):
        body = {
            "origin": origin, "destination": destination,
            "departure_date_range": {"start": start.isoformat(), "end": end.isoformat()},
            "adults": passengers, "cabin_class": "economy", "max_stops": max_connections, "market": self.market,
        }
        if stay_days is not None:
            body["stay_days"] = stay_days
        if CHECKED_BAGS.get():
            body["checked_bags"] = CHECKED_BAGS.get()
        try:
            r = await self.client.post("/api/fares/cheapest-dates", json=body)
            self._check_account(r)
            r.raise_for_status()
        except httpx.HTTPError:
            return []
        out = []
        for row in r.json().get("dates", []):
            try:
                price = row.get("price") or None
                out.append(DateFare(
                    departure_date=date.fromisoformat(row["departure_date"][:10]),
                    return_date=date.fromisoformat(row["return_date"][:10]) if row.get("return_date") else None,
                    price_cents=int(round(float(price["amount"]) * 100)) if price else None,
                    currency=(price or {}).get("currency", "USD"),
                ))
            except (KeyError, ValueError, TypeError):
                continue
        return out

    supports_sellers = True

    async def _seller_prices(self, offer: FlightOffer, extra: dict) -> List[SellerOffer]:
        """Ignav booking-links: every shop selling these exact flights, with its price.

        Only options that cover the whole ticket are kept (a shop selling just one leg of a
        round trip isn't a like-for-like price). No usable links is a 404 that costs nothing.
        """
        if not extra.get("ignav_id"):
            return []
        body = {"ignav_id": extra["ignav_id"], "market": self.market}
        if extra.get("adults"):
            body["adults"] = extra["adults"]
        try:
            r = await self.client.post("/api/fares/booking-links", json=body)
            self._check_account(r)
            if r.status_code == 404:
                return []
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []
        options = data.get("booking_options") or []
        all_legs = set()
        for opt in options:
            all_legs |= set(opt.get("legs") or [])
        rows: List[SellerOffer] = []
        for opt in options:
            if all_legs and set(opt.get("legs") or []) != all_legs:
                continue
            for link in opt.get("links") or []:
                if not link.get("url"):
                    continue
                price = link.get("price") or {}
                try:
                    amount = float(price["amount"]) if price.get("amount") not in (None, "") else None
                except (TypeError, ValueError):
                    amount = None
                rows.append(SellerOffer(
                    name=link.get("provider_name") or "Seller",
                    kind="airline" if link.get("provider_type") == "airline" else "third_party",
                    price=amount if amount else None,
                    currency=price.get("currency") or offer.currency,
                    url=link["url"],
                    exact=link.get("specificity") != "search_results",
                    fare_name=link.get("fare_name"),
                ))
        return rows

    async def booking_links(self, offer_id: str) -> List[dict]:
        """Exact-flight links for unlock: the same (cached) seller check, so no second charge."""
        return [{"provider_name": r.name, "url": r.url, "provider_type": r.kind}
                for r in await self.seller_prices(offer_id)]

    async def book(self, offer_id: str, passengers: List[Passenger]) -> BookingConfirmation:
        raise BookingError("Ignav is search-only: book this leg through its booking link")

    async def cancel(self, order_id: str) -> None:
        raise BookingError("Ignav is search-only")
