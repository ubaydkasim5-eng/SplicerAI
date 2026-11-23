"""API and domain schemas."""
from datetime import date, datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator


# ---------- Module A: search input ----------

class SearchRequest(BaseModel):
    origin: str = Field(..., description="Origin IATA code")
    destination: str = Field(..., description="Destination IATA code")
    departure_date: date
    return_date: Optional[date] = None
    # Kept for older clients; stop_nights is the real control.
    stopover_mode: bool = False
    # Stop lengths to search: 0 = same day, 1 = next day. None = both (recommended).
    stop_nights: Optional[List[int]] = None
    passengers: int = Field(1, ge=1, le=9)
    # Price every ticket with one checked bag per traveller, so splits compare fairly.
    checked_bag: bool = False
    # Flexible dates: show a grid of regular fares for +/- this many days (0 = exact dates only).
    flex_days: int = Field(0, ge=0, le=3)
    # Also fly from / to other airports in the same metro area (Love Field for Dallas, Gatwick
    # for London). On by default: it finds splices the main airports miss, and the extra
    # searches stay inside the per-direction request cap. Turn off for "exact airports only".
    nearby: bool = True
    # ISO-2 passport country; enables the visa screen at the split point.
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)

    @field_validator("stop_nights", mode="before")
    @classmethod
    def _nights(cls, v):
        if v is None or v == "" or v == "any":
            return None
        if isinstance(v, str):
            v = [x for x in v.split(",") if x.strip()]
        try:
            out = sorted({int(x) for x in v})
        except (TypeError, ValueError):
            raise ValueError("stop_nights must be 0 (same day) and/or 1 (next day), e.g. [0, 1]")
        if not out:
            return None
        if out[0] < 0 or out[-1] > 1:
            raise ValueError("stop_nights must be 0 (same day) or 1 (next day)")
        return out

    @field_validator("nationality", mode="before")
    @classmethod
    def _iso2(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if not isinstance(v, str) or len(v.strip()) != 2 or not v.strip().isalpha():
            raise ValueError("nationality must be a 2-letter country code")
        return v.strip().upper()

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


class Carrier(BaseModel):
    """An airline that sells or flies part of a ticket."""
    code: str
    name: str


class Segment(BaseModel):
    """One actual flight inside a ticket. A ticket with stops has several."""
    flight_number: str
    carrier_code: str
    origin: str
    destination: str
    departs_at: datetime          # UTC
    arrives_at: datetime          # UTC
    departs_local: str
    arrives_local: str
    duration_minutes: int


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
    checked_bags: Optional[int] = None   # included checked bags per passenger, when the source says
    via: List[str] = []                  # airports where this ticket connects, in order (empty = nonstop or unknown)
    carriers: List[Carrier] = []         # every marketing airline on the ticket, in flight order
    segments: List[Segment] = []         # every flight on the ticket, in order (empty = unknown)
    # Bag pricing when a checked bag was requested: reported_included | estimated | unknown.
    bag_pricing: Optional[str] = None
    price_verified: Optional[bool] = None   # False: the source could not confirm this price
    observed_at: Optional[datetime] = None  # when the source last saw this price
    # Last segment of a ticket with stops: the flight that actually lands at a connection.
    final_flight: Optional[str] = None
    final_departs_local: Optional[str] = None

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
    miss_chance: Optional[float] = None   # history-based chance of missing the connection
    history: Optional[str] = None         # what that chance is based on, in plain words
    # Whole-trip model (risk engine v1). Shown to travellers: grade, reasons, transfer steps,
    # recovery options. completion_chance and factors are kept for calibration, not displayed.
    grade: Optional[str] = None                   # A (safest) .. D
    completion_chance: Optional[float] = None     # chance the whole trip works, 0..1
    transfer_minutes: Optional[int] = None        # typical time needed between the two tickets
    transfer_steps: List["TransferStep"] = []
    recovery_options: Optional[int] = None        # later ticket-2 flights within 24 h
    weather: Optional[str] = None                 # weather / season note for the connection day
    factors: Dict[str, float] = {}                # each failure chance, for the prediction log

    # What travellers see: safety out of 10 with a colour and words (app/scores.py).
    @computed_field
    @property
    def safety(self) -> float:
        from .scores import safety
        return safety(self.completion_chance, self.miss_chance, self.score, self.grade)

    @computed_field
    @property
    def safety_tone(self) -> str:                 # green | lime | amber | red
        from .scores import safety_band
        return safety_band(self.safety)[0]

    @computed_field
    @property
    def safety_label(self) -> str:
        from .scores import safety_band
        return safety_band(self.safety)[1]


class TransferStep(BaseModel):
    label: str
    minutes: int          # typical
    slow_minutes: int     # bad but plausible day


# ---------- Module E: output ----------

class WaypointOut(BaseModel):
    airport: AirportOut
    weekly_frequency: Optional[int] = None   # flights/week on the thinner of its two legs, if known
    cross_track_km: float
    detour_ratio: float
    traffic_score: float
    selected_by: str = "corridor"            # fare_memory | route_map | corridor | hub | exploration
    estimated_total_usd: Optional[float] = None   # Pass 1 estimate from fare memory, per passenger
    priced: bool = True                      # False when Pass 2 pruned it before pricing leg 2


class Money(BaseModel):
    amount: float
    currency: str


class VisaStatus(str, Enum):
    ok = "ok"
    action = "action"        # e-visa / ETA / visa on arrival needed
    blocked = "blocked"      # visa required
    unknown = "unknown"


class VisaCheck(BaseModel):
    status: VisaStatus
    requirement: Optional[str] = None
    note: str


class SpliceMode(str, Enum):
    express = "express"      # Mode A: same-day connection
    stopover = "stopover"    # Mode B: day-after / extended stay


class Itinerary(BaseModel):
    id: str
    mode: SpliceMode
    stop_nights: int = 0                     # 0 same day, 1 next day
    stop_label: str = "Same day"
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
    # Launch lever: flat fee to unlock the spliced route; shown only when savings exceed it.
    service_fee: float = 0.0
    savings_after_fee: float = 0.0
    fx_converted: bool = False               # a leg was priced in another currency and converted
    visa: Optional[VisaCheck] = None
    notices: List[str] = []
    # Return searches only: what this split means for the whole trip. When set,
    # direct_price / net_savings / savings_pct / savings_after_fee are whole-trip
    # figures measured against the cheapest regular way to do the trip.
    trip: Optional["TripContext"] = None
    convenience: Optional["ConvenienceScore"] = None
    value: Optional["ValueBreakdown"] = None    # real saving after risk and hassle (app/value.py)
    # How this split finds its price, in words: "Leaves from Love Field (DAL)",
    # "Positioning flight to New York (JFK)".
    tricks: List[str] = []


class ValueBreakdown(BaseModel):
    """What a splice is really worth, in the trip's currency, for all travellers."""
    saving: float                # after Splicer's fee
    risk_cost: float             # chance the trip breaks x what rescuing it typically costs
    hassle_cost: float           # ease-score deductions other than time, priced per point
    time_cost: float             # extra hours vs the regular ticket, priced per hour
    real_saving: float           # saving - the three costs above
    effective_price: float       # ticket price + risk + hassle costs (time is weighed separately when sorting)


class ConvenienceFactor(BaseModel):
    label: str
    points: int                  # taken off 100


class ConvenienceScore(BaseModel):
    """How much hassle a splice adds vs the regular ticket (see app/convenience.py)."""
    score: int                   # 0 (hardest) .. 100 (as easy as the regular ticket)
    label: str                   # Easy | Manageable | Tiring | Hard
    extra_minutes: int           # total trip time minus the regular ticket's
    saving_per_extra_hour: Optional[float] = None   # net savings / extra hours, when 30+ min extra
    factors: List[ConvenienceFactor] = []
    model: str = "convenience-v1"
    airport_night: bool = False  # a same-day split with the night spent in the airport
    time_points: int = 0         # the part of the deductions that comes from extra travel time

    @computed_field
    @property
    def ease(self) -> float:                      # out of 10
        return round(self.score / 10, 1)

    @computed_field
    @property
    def ease_tone(self) -> str:                   # green | lime | amber | red
        from .scores import ease_band
        return ease_band(self.ease)[0]


class TripContext(BaseModel):
    """This split, completed by the cheapest option for the other direction."""
    baseline: float                          # cheapest regular whole trip
    baseline_kind: str                       # round_trip | one_ways
    other_direction: float                   # cheapest way to fly the other direction
    other_kind: str                          # one_way | split
    other_fee: float = 0.0                   # Splicer fee for the other direction, if it is a split
    total: float                             # this split + other direction (tickets only)


class TripFare(BaseModel):
    """One regular ticket covering both directions."""
    id: str
    price_cents: int                         # total for all passengers
    currency: str
    outbound: "FlightOffer"
    inbound: "FlightOffer"
    source: str

    @computed_field
    @property
    def price(self) -> float:
        return self.price_cents / 100


class RoundTripSplice(BaseModel):
    """Two regular round trips: home <-> hub, then hub <-> destination inside it."""
    id: str
    hub: AirportOut
    to_hub: TripFare                         # ticket A
    hub_to_destination: TripFare             # ticket B
    total: float
    currency: str
    baseline: float                          # cheapest regular whole trip
    baseline_kind: str                       # round_trip | one_ways
    savings: float
    savings_pct: float
    outbound_layover_minutes: int
    outbound_stop_label: str
    return_layover_minutes: int
    return_stop_label: str
    mct_minutes: int
    risk: RiskAssessment
    date_changes: List[str] = []             # empty = exactly the dates asked for
    to_hub_links: List["BookingLink"] = []
    hub_to_destination_links: List["BookingLink"] = []
    notices: List[str] = []


class TripSummary(BaseModel):
    """Return searches: is splitting cheaper than simply buying the trip?"""
    currency: str
    round_trip: Optional[TripFare] = None
    one_ways_total: Optional[float] = None   # regular one-way out + regular one-way back
    baseline: Optional[float] = None         # cheapest regular whole trip
    baseline_kind: Optional[str] = None      # round_trip | one_ways
    best_total: Optional[float] = None       # cheapest whole trip including splits
    best_outbound: Optional[str] = None      # one_way | split
    best_inbound: Optional[str] = None
    savings: float = 0.0                     # baseline - best_total (before fees)
    fees: float = 0.0                        # Splicer fees the best combination would pay
    best_split_total: Optional[float] = None # cheapest whole trip using a split, even if it loses
    fee_per_split: float = 0.0
    best_round_trip_split: Optional[float] = None   # cheapest round-trip split total, if any beat the baseline
    verdict: str                             # split | round_trip_split | round_trip | one_ways | no_fares
    message: str
    hidden_not_cheaper: int = 0              # splits dropped: cheaper one way, not for the trip
    links: List["BookingLink"] = []


class StopOption(BaseModel):
    """One chip in the results header: the best splice for each stop length."""
    nights: int
    label: str
    count: int
    best_savings: float
    best_spliced_price: float
    currency: str


class RegularOption(BaseModel):
    """Another plain single ticket worth knowing about: the nonstop, the fastest..."""
    tag: str                    # "Cheapest nonstop" | "Fastest" | "Next cheapest"
    flight: FlightOffer


class DirectionResult(BaseModel):
    origin: AirportOut
    destination: AirportOut
    date: date
    distance_km: float
    baseline: Optional[FlightOffer] = None
    baseline_links: List["BookingLink"] = []        # where to buy the regular ticket
    alternatives: List[RegularOption] = []          # other regular tickets from the same search
    waypoints_considered: List[WaypointOut]
    combinations_evaluated: int
    itineraries: List[Itinerary]
    stop_options: List[StopOption] = []
    provider_requests: int = 0               # paid live searches spent on this direction
    hidden_by_visa: int = 0


class GridCell(BaseModel):
    departure_date: date
    return_date: Optional[date] = None
    price: Optional[float] = None         # cheapest regular fare, whole trip, all travellers
    currency: str = "USD"


class FareGrid(BaseModel):
    """Regular fares around the chosen dates, like a flight site's date grid."""
    departure_dates: List[date]
    return_dates: List[date] = []         # empty for one-way
    cells: List[GridCell]
    cheapest: Optional[GridCell] = None
    requests: int = 0


class QuickFares(BaseModel):
    """The regular fares only, fetched first so the page can show them while splits load."""
    outbound: Optional[FlightOffer] = None
    inbound: Optional[FlightOffer] = None
    round_trip: Optional[TripFare] = None


class SearchMeta(BaseModel):
    inventory_source: str
    waypoint_source: str
    on_time_source: str
    generated_at: datetime
    fx_source: str = "n/a"
    fare_memory_observations: int = 0
    search_id: Optional[str] = None
    prices_checked_at: Optional[datetime] = None   # oldest price shown in this response


class SearchResponse(BaseModel):
    query: SearchRequest
    outbound: DirectionResult
    inbound: Optional[DirectionResult] = None
    trip: Optional[TripSummary] = None
    round_trip_splits: List[RoundTripSplice] = []
    price_hints: List["PriceHint"] = []
    meta: SearchMeta


class PriceHint(BaseModel):
    """A cached fare seen elsewhere that beats our live price: a lead, not a bookable offer."""
    route: str                  # "DFW ⇄ DXB"
    label: str                  # "Whole trip" | "Ticket A to Dubai"
    price: float
    currency: str
    live_price: Optional[float] = None
    airline: Optional[str] = None
    departs_on: Optional[date] = None
    returns_on: Optional[date] = None
    source: str
    url: Optional[str] = None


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
    # Same as the search, so the protection price is recomputed on the same risk.
    checked_bag: bool = False
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)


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


# ---------- Launch lever: unlock + deep links ----------

class UnlockRequest(BaseModel):
    leg_offer_ids: List[str] = Field(..., min_length=2, max_length=4)
    payment_method: str = Field(..., description="Tokenised payment method for the service fee")
    search_id: Optional[str] = None
    idempotency_key: Optional[str] = Field(None, max_length=120)
    # Same as the search: used for the trip's transfer check-ins (citizen or visitor lane).
    checked_bag: bool = False
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)
    email: Optional[str] = Field(None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)  # flight-change alerts


class BookingLink(BaseModel):
    provider_name: str
    url: str
    provider_type: Optional[str] = None      # airline | third_party | search


class SellerOffer(BaseModel):
    """One shop selling the exact same flights: the airline itself or a travel agency."""
    name: str
    kind: str = "third_party"               # airline | third_party
    price: Optional[float] = None           # in the ticket's currency; None = price not given
    currency: str = "USD"
    url: str
    exact: bool = True                      # link opens these flights (not a results page)
    fare_name: Optional[str] = None


class SellerCheckRequest(BaseModel):
    offer_ids: List[str] = Field(..., min_length=1, max_length=4)


class SellerCheck(BaseModel):
    """Every seller's price for one ticket, checked when someone is about to book."""
    offer_id: str
    search_price: Optional[float] = None
    currency: str = "USD"
    sellers: List[SellerOffer] = []
    cheapest: Optional[SellerOffer] = None
    saving: float = 0.0                      # search price minus the cheapest seller, if lower
    expired: bool = False
    message: Optional[str] = None


class UnlockedLeg(BaseModel):
    offer: FlightOffer
    links: List[BookingLink]


class UnlockResult(BaseModel):
    status: str                              # unlocked | payment_declined
    fee_charged: float = 0.0
    currency: str = "USD"
    payment_reference: Optional[str] = None
    legs: List[UnlockedLeg] = []
    message: str
    warnings: List[str] = []
    trip_id: Optional[str] = None            # private id for the trip check-in page (/trip/<id>)


class TripStep(BaseModel):
    step: str
    label: str
    at: Optional[float] = None               # unix seconds when the traveller tapped


class TripView(BaseModel):
    id: str
    origin: str
    hub: str
    destination: str
    legs: List[dict]
    checked_bag: bool
    grade: Optional[str] = None
    transfer_minutes: Optional[int] = None
    steps: List[TripStep]
    credit: float = 0.0                      # earned, USD
    credit_available: float = 0.0            # offered for checking in, USD
    credit_needs_steps: int = 3
    outcome: Optional[str] = None
    outcome_source: Optional[str] = None
    ask_outcome: bool = False
    nationality: Optional[str] = None
    international: bool = True
    has_email: bool = False
    stop_rating: Optional[int] = None        # 1..5, how the stop felt
    alerts: List["TripAlert"] = []           # flight changes found by the watcher, newest first
    stopover: Optional[dict] = None          # stopover kit (app/stopover.py)


class TripAlert(BaseModel):
    at: float
    severity: str                            # broken | tight | changed
    kind: str
    message: str
    options: List[str] = []


class TripRatingRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5)


class TripEmailRequest(BaseModel):
    email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)


class WatchRequest(BaseModel):
    email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    origin: str = Field(..., min_length=3, max_length=3)
    destination: str = Field(..., min_length=3, max_length=3)
    departure_date: date
    min_saving: float = Field(100, ge=10, le=5000)
    passengers: int = Field(1, ge=1, le=9)
    checked_bag: bool = False
    nationality: Optional[str] = Field(None, min_length=2, max_length=2)


class WatchView(BaseModel):
    id: str
    origin: str
    destination: str
    depart_on: date
    min_saving: float
    active: bool
    checks: int = 0
    alerts_sent: int = 0
    last_saving: Optional[float] = None


class TripStepRequest(BaseModel):
    step: str


class TripOutcomeRequest(BaseModel):
    outcome: str
    detail: Optional[str] = Field(None, max_length=500)


# Forward references (BookingLink is declared after the search models).
RiskAssessment.model_rebuild()
Itinerary.model_rebuild()
RoundTripSplice.model_rebuild()
TripSummary.model_rebuild()
DirectionResult.model_rebuild()
SearchResponse.model_rebuild()
TripView.model_rebuild()
Itinerary.model_rebuild()
