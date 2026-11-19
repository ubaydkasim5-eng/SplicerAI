"""Module F: atomic checkout & booking queue.

A spliced itinerary is two independent airline orders, so "atomic" is implemented
as a saga:

  1. Authorize (hold) the traveller's card for the full amount. Nothing is charged.
  2. Submit both airline orders to the booking queue; workers execute them in
     parallel.
  3a. Both confirmed  -> issue protection (optional) -> capture the hold.
  3b. Any failure     -> cancel every order that did confirm, void the hold.

If a compensating cancellation itself fails the result is `rollback_incomplete`
and the stranded order is reported for manual handling; the card is still not
charged.
"""
import asyncio
import uuid
from functools import partial
from typing import Awaitable, Callable, Dict, List, Optional

from zoneinfo import ZoneInfo

from .config import Settings
from .matching import classify, self_transfer_mct
from .transfer import TransferData
from .weather import WeatherTable
from .models import BookingRecord, CheckoutRequest, CheckoutResult, CheckoutStatus, FlightOffer
from .providers.flights import BookingError, FlightProvider, OfferExpired
from .providers.services import (
    InsuranceError,
    InsuranceProvider,
    OnTimeProvider,
    PaymentDeclined,
    PaymentError,
    PaymentGateway,
)
from .waypoints import InMemoryWaypointRepository, UnknownAirport


class CheckoutValidationError(Exception):
    pass


class BookingQueue:
    """Bounded pool of async workers draining a shared job queue.

    Each job gets a timeout. Only errors explicitly marked retryable are retried,
    because blindly re-sending an order create can double-book.
    """

    def __init__(self, workers: int = 4, timeout: float = 30.0, max_attempts: int = 2):
        self.workers = workers
        self.timeout = timeout
        self.max_attempts = max_attempts
        self._queue: Optional[asyncio.Queue] = None
        self._tasks: List[asyncio.Task] = []

    async def start(self) -> None:
        if self._tasks:
            return
        self._queue = asyncio.Queue()
        self._tasks = [asyncio.create_task(self._worker()) for _ in range(self.workers)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        self._queue = None

    async def submit(self, job: Callable[[], Awaitable]):
        """Enqueue a job and wait for its result (or raise its exception)."""
        await self.start()
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._queue.put((job, future))
        return await future

    async def _worker(self) -> None:
        while True:
            job, future = await self._queue.get()
            try:
                result = await self._run(job)
                if not future.done():
                    future.set_result(result)
            except asyncio.CancelledError:
                if not future.done():
                    future.set_exception(BookingError("Booking queue shut down"))
                raise
            except Exception as e:  # delivered to the submitter, never kills the worker
                if not future.done():
                    future.set_exception(e)
            finally:
                self._queue.task_done()

    async def _run(self, job):
        attempt = 0
        while True:
            attempt += 1
            try:
                return await asyncio.wait_for(job(), timeout=self.timeout)
            except asyncio.TimeoutError:
                # Outcome unknown: do not retry an order that may have gone through.
                raise BookingError("Booking timed out")
            except BookingError as e:
                if not e.retryable or attempt >= self.max_attempts:
                    raise
                await asyncio.sleep(0.25 * attempt)


class CheckoutService:
    def __init__(
        self,
        settings: Settings,
        flights: FlightProvider,
        payments: PaymentGateway,
        insurance: InsuranceProvider,
        queue: BookingQueue,
        on_time: OnTimeProvider,
        waypoints: InMemoryWaypointRepository,
        transfers: Optional[TransferData] = None,
        weather: Optional[WeatherTable] = None,
        forecast_condition=None,
    ):
        self.settings = settings
        self.flights = flights
        self.payments = payments
        self.insurance = insurance
        self.queue = queue
        self.on_time = on_time
        self.waypoints = waypoints
        self.transfers = transfers or TransferData()
        self.weather = weather or WeatherTable()
        self.forecast_condition = forecast_condition
        self._runs: Dict[str, asyncio.Future] = {}

    async def execute(self, req: CheckoutRequest) -> CheckoutResult:
        """Idempotent: a repeated idempotency_key returns the first run's result."""
        key = req.idempotency_key
        if not key:
            return await self._execute(req, uuid.uuid4().hex)
        if key in self._runs:
            return await asyncio.shield(self._runs[key])
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._runs[key] = future
        try:
            result = await self._execute(req, key)
            future.set_result(result)
            return result
        except BaseException as e:
            del self._runs[key]  # validation errors may be corrected and retried
            future.set_exception(e)
            future.exception()   # mark retrieved
            raise

    def _load_offers(self, req: CheckoutRequest) -> List[FlightOffer]:
        try:
            legs = [self.flights.offers.get(oid)[0] for oid in req.leg_offer_ids]
        except OfferExpired as e:
            raise CheckoutValidationError(f"Offer {e} has expired; search again for current prices")
        l1, l2 = legs
        if l1.destination != l2.origin:
            raise CheckoutValidationError("Legs do not connect at the same airport")
        if l2.departs_at <= l1.arrives_at:
            raise CheckoutValidationError("Leg 2 departs before Leg 1 arrives")
        if l1.currency != l2.currency:
            raise CheckoutValidationError("Legs are priced in different currencies")
        return legs

    async def _protection_premium(self, legs: List[FlightOffer], fare_cents: int, checked_bag: bool = False,
                                  nationality: Optional[str] = None) -> int:
        """Same risk-based quote the search showed, recomputed server-side."""
        l1, l2 = legs
        try:
            mct = self_transfer_mct(
                self.waypoints.get_airport(l1.origin),
                self.waypoints.get_airport(l1.destination),
                self.waypoints.get_airport(l2.destination),
                self.settings,
            )
        except UnknownAirport as e:
            raise CheckoutValidationError(f"Unknown airport {e.args[0]}")
        layover = int((l2.departs_at - l1.arrives_at).total_seconds() // 60)
        hub = self.waypoints.get_airport(l1.destination)
        dest = self.waypoints.get_airport(l2.destination)
        tz = ZoneInfo(hub.tz)
        nights = (l2.departs_at.astimezone(tz).date() - l1.arrives_at.astimezone(tz).date()).days
        origin = self.waypoints.get_airport(l1.origin)
        bucket = classify(layover, nights, mct + self.settings.safety_buffer, self.settings,
                          origin.country != hub.country or dest.country != hub.country)

        def country(iata):
            try:
                return self.waypoints.get_airport(iata).country
            except (KeyError, UnknownAirport):
                return None

        async def no_forecast(_hub, _on):
            return None

        from .engine import assess_splice
        condition = self.forecast_condition or no_forecast
        assessment = await assess_splice(
            l1, l2, hub, dest, layover, mct, bool(bucket), checked_bag, nationality,
            await self.on_time.history(l1), await self.on_time.history(l2),
            self.transfers, self.weather, condition, country,
        )
        return self.insurance.quote_cents(fare_cents, assessment.score)

    async def _execute(self, req: CheckoutRequest, key: str) -> CheckoutResult:
        legs = self._load_offers(req)
        currency = legs[0].currency
        # Amounts always come from server-side offers, never from the client.
        fare_cents = sum(l.price_cents for l in legs)
        premium_cents = 0
        if req.add_protection:
            premium_cents = await self._protection_premium(legs, fare_cents, req.checked_bag, req.nationality)

        # 1. Hold funds.
        try:
            payment_id = await self.payments.authorize(
                fare_cents + premium_cents, currency, req.payment_method, key
            )
        except PaymentDeclined as e:
            return CheckoutResult(
                status=CheckoutStatus.payment_declined, currency=currency, message=f"Payment declined: {e}"
            )
        except PaymentError as e:
            return CheckoutResult(
                status=CheckoutStatus.payment_declined, currency=currency, message=f"Payment could not be authorized: {e}"
            )

        # 2. Book both legs in parallel through the queue.
        outcomes = await asyncio.gather(
            *(self.queue.submit(partial(self.flights.book, l.id, req.passengers)) for l in legs),
            return_exceptions=True,
        )
        records: List[BookingRecord] = []
        for leg, outcome in zip(legs, outcomes):
            if isinstance(outcome, BaseException):
                records.append(BookingRecord(offer_id=leg.id, status="failed", error=str(outcome) or type(outcome).__name__))
            else:
                records.append(
                    BookingRecord(
                        offer_id=leg.id,
                        status="confirmed",
                        order_id=outcome.order_id,
                        booking_reference=outcome.booking_reference,
                    )
                )

        if any(r.status != "confirmed" for r in records):
            return await self._roll_back(records, payment_id, currency, "One or more airline orders failed")

        # 3a. Protection, then capture.
        warnings: List[str] = []
        policy_id = None
        if req.add_protection:
            try:
                policy_id = await self.insurance.issue_policy(legs, req.passengers, premium_cents)
            except InsuranceError as e:
                premium_cents = 0
                warnings.append(f"Missed-connection protection could not be issued and was not charged: {e}")

        try:
            await self.payments.capture(payment_id, fare_cents + premium_cents)
        except PaymentError as e:
            return await self._roll_back(records, payment_id, currency, f"Payment capture failed: {e}")

        return CheckoutResult(
            status=CheckoutStatus.confirmed,
            bookings=records,
            amount_charged=(fare_cents + premium_cents) / 100,
            currency=currency,
            payment_reference=payment_id,
            protection_policy_id=policy_id,
            warnings=warnings,
            message="Both flights are booked.",
        )

    async def _roll_back(
        self, records: List[BookingRecord], payment_id: str, currency: str, reason: str
    ) -> CheckoutResult:
        """Cancel every confirmed order and release the card hold."""
        confirmed = [r for r in records if r.status == "confirmed"]
        results = await asyncio.gather(
            *(self.flights.cancel(r.order_id) for r in confirmed), return_exceptions=True
        )
        warnings: List[str] = []
        for r, res in zip(confirmed, results):
            if isinstance(res, BaseException):
                r.status = "cancel_failed"
                r.error = str(res)
                warnings.append(f"Order {r.order_id} could not be cancelled automatically and needs manual review")
            else:
                r.status = "cancelled"

        try:
            await self.payments.void(payment_id)
        except PaymentError as e:
            warnings.append(f"Card hold {payment_id} could not be released automatically: {e}")

        incomplete = bool(warnings)
        return CheckoutResult(
            status=CheckoutStatus.rollback_incomplete if incomplete else CheckoutStatus.rolled_back,
            bookings=records,
            amount_charged=0.0,
            currency=currency,
            payment_reference=payment_id,
            warnings=warnings,
            message=(
                f"{reason}. Rollback needs manual review; you have not been charged."
                if incomplete
                else f"{reason}. Nothing was booked and you have not been charged."
            ),
        )
