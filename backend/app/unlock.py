"""Launch lever: charge a flat fee to unlock a spliced route, then hand over booking links.

The traveller books each ticket themselves (deep links), so Splicer never takes
ticketing risk at launch. The fee is charged in USD, captured immediately.
"""
import asyncio
import uuid
from typing import Dict, List

from .config import Settings
from .links import departure_date, search_links
from .models import BookingLink, FlightOffer, UnlockedLeg, UnlockRequest, UnlockResult
from .providers.flights import FlightProvider, OfferExpired
from .providers.services import PaymentDeclined, PaymentError, PaymentGateway


class UnlockValidationError(Exception):
    pass


class UnlockService:
    def __init__(self, settings: Settings, flights: FlightProvider, payments: PaymentGateway, telemetry=None,
                 predictions=None, trips=None, country=None):
        self.settings = settings
        self.predictions = predictions
        self.trips = trips
        self.country = country or (lambda iata: None)
        self.flights = flights
        self.payments = payments
        self.telemetry = telemetry
        self._done: Dict[str, UnlockResult] = {}
        self._lock = asyncio.Lock()

    def _legs(self, req: UnlockRequest) -> List[FlightOffer]:
        try:
            legs = [self.flights.offers.get(oid)[0] for oid in req.leg_offer_ids]
        except OfferExpired as e:
            raise UnlockValidationError(f"Offer {e} has expired; search again for current prices")
        for a, b in zip(legs, legs[1:]):
            if a.destination != b.origin or b.departs_at <= a.arrives_at:
                raise UnlockValidationError("Tickets do not connect")
        return legs

    async def _links(self, offer: FlightOffer) -> List[BookingLink]:
        exact: List[BookingLink] = []
        getter = getattr(self.flights, "booking_links", None)
        if getter:
            try:
                exact = [BookingLink(**l) for l in await getter(offer.id)]
            except Exception:
                exact = []
        return exact + search_links(offer, departure_date(offer))

    async def execute(self, req: UnlockRequest) -> UnlockResult:
        key = req.idempotency_key
        async with self._lock:
            if key and key in self._done:
                return self._done[key]
            legs = self._legs(req)
            fee_cents = int(round(self.settings.service_fee_usd * 100))
            pid = None
            if fee_cents > 0:
                try:
                    pid = await self.payments.authorize(fee_cents, "USD", req.payment_method, key or uuid.uuid4().hex)
                    await self.payments.capture(pid, fee_cents)
                except PaymentDeclined as e:
                    return UnlockResult(status="payment_declined", message=f"Payment declined: {e}")
                except PaymentError as e:
                    if pid:
                        try:
                            await self.payments.void(pid)
                        except PaymentError:
                            pass
                    return UnlockResult(status="payment_declined", message=f"Payment failed: {e}")
            unlocked = [UnlockedLeg(offer=l, links=await self._links(l)) for l in legs]
            result = UnlockResult(
                status="unlocked",
                fee_charged=fee_cents / 100,
                payment_reference=pid,
                legs=unlocked,
                message="Book each ticket separately, in order, using the links below.",
                warnings=["Prices can change before you book; book ticket 1 first, then ticket 2 straight away."],
            )
            if self.telemetry is not None:
                self.telemetry.funnel("unlock", req.search_id, fee_cents / 100)
            if len(legs) == 2:
                import hashlib
                itin = hashlib.sha1(f"{legs[0].id}+{legs[1].id}".encode()).hexdigest()[:16]
                if self.predictions is not None:
                    self.predictions.mark_unlocked(itin, req.search_id)
                if self.trips is not None:
                    hub_country = self.country(legs[0].destination)
                    arriving_from = legs[0].via[-1] if legs[0].via else legs[0].origin
                    from_country = self.country(arriving_from)
                    result.trip_id = self.trips.create(
                        legs, req.search_id, itin, req.checked_bag, req.nationality, hub_country,
                        international=from_country is None or from_country != hub_country, email=req.email)
            if key:
                self._done[key] = result
            return result
