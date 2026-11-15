"""API and domain schemas."""
from datetime import date, datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator


# ---------- Module A: search input ----------

class SearchRequest(BaseModel):
    origin: str = Field(..., description="Origin IATA code")
    destination: str = Field(..., description="Destination IATA code")
    departure_date: date
    return_date: Optional[date] = None
    stopover_mode: bool = False
    passengers: int = Field(1, ge=1, le=9)

    @field_validator("origin", "destination", mode="before")
    @classmethod
    def _iata(cls, v):
        if not isinstance(v, str):
            raise ValueError("must be a 3-letter IATA code")
        v = v.strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise ValueError("must be a 3-letter IATA code")
        return v

    @model_validator(mode="after")
    def _consistency(self):
        if self.origin == self.destination:
            raise ValueError("origin and destination must differ")
        if self.departure_date < date.today():
            raise ValueError("departure_date is in the past")
        if self.return_date and self.return_date < self.departure_date:
            raise ValueError("return_date is before departure_date")
        return self


# ---------- Inventory ----------

class AirportOut(BaseModel):
    iata: str
    name: str
    city: str
    country: str
    lat: float
    lon: float


class FlightOffer(BaseModel):
    """One bookable single-ticket offer for one direction of travel."""
    id: str
    origin: str
    destination: str
    carrier_code: str
    carrier_name: str
    flight_number: str
    departs_at: datetime          # UTC
    arrives_at: datetime          # UTC
    departs_local: str            # ISO, airport local time
    arrives_local: str
    duration_minutes: int
    stops: int = 0
    price_cents: int              # total for all passengers
    currency: str = "USD"
    source: str = "mock"

    @computed_field
    @property
    def price(self) -> float:
        return self.price_cents / 100


# ---------- Module D: risk ----------

class RiskLevel(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"


class RiskAssessment(BaseModel):
    level: RiskLevel
    score: int                    # 0 (worst) .. 100 (safest)
    buffer_minutes: int           # layover minus MCT
    on_time_rate: float           # historical on-time rate of the inbound leg
    reasons: List[str]


# ---------- Module E: output ----------

class WaypointOut(BaseModel):
    airport: AirportOut
    cross_track_km: float
    detour_ratio: float
    traffic_score: float


class Money(BaseModel):
    amount: float
    currency: str


class Itinerary(BaseModel):
    id: str
    waypoint: AirportOut
    legs: List[FlightOffer]
    layover_minutes: int
    mct_minutes: int
    total_duration_minutes: int
    risk: RiskAssessment
    direct_price: float
    spliced_price: float
    net_savings: float
    savings_pct: float
    protection_quote: Optional[Money] = None
    currency: str


class DirectionResult(BaseModel):
    origin: AirportOut
    destination: AirportOut
    date: date
    distance_km: float
    baseline: Optional[FlightOffer] = None
    waypoints_considered: List[WaypointOut]
    combinations_evaluated: int
    itineraries: List[Itinerary]


class SearchMeta(BaseModel):
    inventory_source: str
    waypoint_source: str
    on_time_source: str
    generated_at: datetime


class SearchResponse(BaseModel):
    query: SearchRequest
    outbound: DirectionResult
    inbound: Optional[DirectionResult] = None
    meta: SearchMeta


# ---------- Module F: checkout ----------

class Passenger(BaseModel):
    given_name: str = Field(..., min_length=1, max_length=60)
    family_name: str = Field(..., min_length=1, max_length=60)
    born_on: date
    email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone_number: Optional[str] = None
    title: str = "mr"
    gender: str = "m"


class CheckoutRequest(BaseModel):
    leg_offer_ids: List[str] = Field(..., min_length=2, max_length=2)
    passengers: List[Passenger] = Field(..., min_length=1, max_length=9)
    payment_method: str = Field(..., description="Tokenised payment method, e.g. a Stripe pm_... id")
    add_protection: bool = False
    idempotency_key: Optional[str] = Field(None, max_length=120)


class BookingRecord(BaseModel):
    offer_id: str
    status: str                   # confirmed | failed | cancelled | cancel_failed
    order_id: Optional[str] = None
    booking_reference: Optional[str] = None
    error: Optional[str] = None


class CheckoutStatus(str, Enum):
    confirmed = "confirmed"
    rolled_back = "rolled_back"
    rollback_incomplete = "rollback_incomplete"
    payment_declined = "payment_declined"


class CheckoutResult(BaseModel):
    status: CheckoutStatus
    bookings: List[BookingRecord] = []
    amount_charged: float = 0.0
    currency: str = "USD"
    payment_reference: Optional[str] = None
    protection_policy_id: Optional[str] = None
    warnings: List[str] = []
    message: str
