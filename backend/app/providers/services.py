"""On-time performance, payment and disruption-insurance providers."""
import hashlib
import uuid
from typing import Dict, List, Optional

import httpx

from ..models import FlightOffer, Passenger


# ----------------------------------------------------------------- on-time performance

class OnTimeProvider:
    """Historical on-time rate (0..1) for a flight number on a route.

    Production: implement against OAG Flight Info or Cirium FlightStats ratings.
    """

    name = "base"

    async def on_time_rate(self, offer: FlightOffer) -> float:
        raise NotImplementedError

    async def history(self, offer: FlightOffer):
        """(on-time rate, delay stats or None). Providers with real history return both."""
        return await self.on_time_rate(offer), None


class MockOnTimeProvider(OnTimeProvider):
    """Deterministic synthetic rate in [0.62, 0.95] per flight number."""

    name = "mock"

    async def on_time_rate(self, offer: FlightOffer) -> float:
        h = hashlib.sha256(f"{offer.flight_number}|{offer.origin}|{offer.destination}".encode()).digest()
        return round(0.62 + 0.33 * (int.from_bytes(h[:4], "big") / 2 ** 32), 3)


class DefaultOnTimeProvider(OnTimeProvider):
    """Flat industry-average prior until real on-time data (BTS / OAG / Cirium) is wired in.

    Used with live inventory so risk badges don't show invented per-flight numbers.
    """

    name = "industry default (0.78)"

    async def on_time_rate(self, offer: FlightOffer) -> float:
        return 0.78


# ----------------------------------------------------------------- payments

class PaymentDeclined(Exception):
    pass


class PaymentError(Exception):
    pass


class PaymentGateway:
    """Two-phase card payment: authorize (hold) first, capture only after every
    airline order is confirmed, void if anything fails."""

    name = "base"

    async def authorize(self, amount_cents: int, currency: str, payment_method: str, idempotency_key: str) -> str:
        raise NotImplementedError

    async def capture(self, payment_id: str, amount_cents: int) -> None:
        raise NotImplementedError

    async def void(self, payment_id: str) -> None:
        raise NotImplementedError

    async def aclose(self) -> None:
        pass


class MockPaymentGateway(PaymentGateway):
    name = "mock"
    DECLINE_TOKEN = "pm_mock_decline"

    def __init__(self):
        self.payments: Dict[str, dict] = {}

    async def authorize(self, amount_cents, currency, payment_method, idempotency_key) -> str:
        if payment_method == self.DECLINE_TOKEN:
            raise PaymentDeclined("Card declined")
        pid = "pi_mock_" + uuid.uuid4().hex[:16]
        self.payments[pid] = {"status": "authorized", "authorized": amount_cents, "captured": 0}
        return pid

    async def capture(self, payment_id, amount_cents) -> None:
        p = self.payments[payment_id]
        if p["status"] != "authorized" or amount_cents > p["authorized"]:
            raise PaymentError("Cannot capture")
        p.update(status="captured", captured=amount_cents)

    async def void(self, payment_id) -> None:
        self.payments[payment_id]["status"] = "voided"


class StripePaymentGateway(PaymentGateway):
    """Stripe PaymentIntents with manual capture. Not exercised by the test-suite."""

    name = "stripe"

    def __init__(self, secret_key: str):
        self.client = httpx.AsyncClient(
            base_url="https://api.stripe.com/v1", auth=(secret_key, ""), timeout=30.0
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _post(self, path: str, data: dict, idem: Optional[str] = None) -> dict:
        headers = {"Idempotency-Key": idem} if idem else {}
        try:
            r = await self.client.post(path, data=data, headers=headers)
        except httpx.HTTPError as e:
            raise PaymentError(str(e))
        body = r.json()
        if r.status_code == 402:
            raise PaymentDeclined(body.get("error", {}).get("message", "Card declined"))
        if r.status_code >= 400:
            raise PaymentError(body.get("error", {}).get("message", f"Stripe error {r.status_code}"))
        return body

    async def authorize(self, amount_cents, currency, payment_method, idempotency_key) -> str:
        pi = await self._post(
            "/payment_intents",
            {
                "amount": amount_cents,
                "currency": currency.lower(),
                "payment_method": payment_method,
                "capture_method": "manual",
                "confirm": "true",
                "automatic_payment_methods[enabled]": "true",
                "automatic_payment_methods[allow_redirects]": "never",
            },
            idem=f"auth-{idempotency_key}",
        )
        if pi.get("status") != "requires_capture":
            raise PaymentDeclined(f"Payment not authorized (status: {pi.get('status')})")
        return pi["id"]

    async def capture(self, payment_id, amount_cents) -> None:
        await self._post(
            f"/payment_intents/{payment_id}/capture",
            {"amount_to_capture": amount_cents},
            idem=f"capture-{payment_id}",
        )

    async def void(self, payment_id) -> None:
        await self._post(f"/payment_intents/{payment_id}/cancel", {}, idem=f"void-{payment_id}")


# ----------------------------------------------------------------- insurance

class InsuranceError(Exception):
    pass


class InsuranceProvider:
    """Missed-connection protection.

    Production: implement against the Cover Genius XCover API (quote -> policy).
    """

    name = "base"

    def quote_cents(self, spliced_price_cents: int, risk_score: int) -> int:
        raise NotImplementedError

    async def issue_policy(self, legs: List[FlightOffer], passengers: List[Passenger], premium_cents: int) -> str:
        raise NotImplementedError


class MockInsuranceProvider(InsuranceProvider):
    name = "mock"

    def __init__(self):
        self.fail = False  # test hook

    def quote_cents(self, spliced_price_cents: int, risk_score: int) -> int:
        """4% of fare at risk score 100, rising linearly to 10% at score 0; $9 minimum."""
        rate = 0.10 - 0.06 * (max(0, min(100, risk_score)) / 100)
        return max(900, int(round(spliced_price_cents * rate)))

    async def issue_policy(self, legs, passengers, premium_cents) -> str:
        if self.fail:
            raise InsuranceError("Underwriter unavailable")
        return "pol_mock_" + uuid.uuid4().hex[:12]
