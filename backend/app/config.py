"""Runtime configuration, read once from environment variables.

Values in backend/.env are loaded first; anything already set in the real
environment wins. Set SPLICER_DOTENV=0 to skip the file (the test-suite does,
so it never spends live API requests).
"""
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

DOTENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def load_dotenv(path: Path = DOTENV_PATH) -> None:
    """Minimal KEY=VALUE reader: comments, blank lines, `export` and quotes handled."""
    if os.environ.get("SPLICER_DOTENV") == "0" or not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and value:
            os.environ.setdefault(key, value)


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    duffel_api_token: Optional[str] = None
    database_url: Optional[str] = None
    stripe_secret_key: Optional[str] = None
    ignav_api_key: Optional[str] = None
    travelpayouts_token: Optional[str] = None     # free Data API: cached fares used as leads
    travelpayouts_marker: Optional[str] = None    # affiliate id appended to Aviasales links
    airlabs_api_key: Optional[str] = None
    flight_provider: str = "auto"           # auto | duffel | ignav | mock
    store_path: str = ":memory:"            # SQLite: fare memory, route map, telemetry
    airports: str = "seed"                  # seed (78 curated) | world (~3,200, OurAirports)
    fx_live: bool = False
    cors_origins: List[str] = field(default_factory=lambda: ["http://localhost:3000"])

    # Module B: corridor geometry
    corridor_width_ratio: float = 0.25      # half-width as a fraction of A->B distance
    corridor_min_half_width_km: float = 250.0
    corridor_max_half_width_km: float = 4000.0  # 2500 cut Dubai on London-Sydney (3% detour, 3,200 km sideways)
    max_detour_ratio: float = 1.40          # (A->H + H->B) / (A->B)
    detour_decay: float = 0.15              # each extra 15% of detour divides a waypoint's score by e (was 0.08:
                                            # too harsh, it favoured Arctic airports on US -> India; 0.25 let
                                            # far-off US airports outrank Dublin on San Francisco -> London)
    min_endpoint_distance_km: float = 200.0  # excludes same-metro airports as waypoints
    max_waypoints: int = 10
    full_frequency_weekly: int = 21         # a waypoint needs 3 flights/day on its thinner leg for full weight

    # Pass 1: shortlist built for free from fare memory, route map and geometry
    pass2_hubs: int = 10                    # finalists priced live (strategy: 15-25 with real data)
    exploration_hubs: int = 3               # of those, slots kept for airports with no price history
    winner_slots: int = 4                   # of those, slots for transfer cities that won on this route before
    hub_slots: int = 8                      # slots for major hubs off the great circle (at most 40% of the list)
    hub_min_pax_m: float = 30.0             # "major hub": measured traffic of at least this (million pax / year)
    hub_detour_decay: float = 0.40          # long-haul connections tolerate detours: much gentler than detour_decay
    region_hub_slots: int = 6               # slots for the usual connection hubs between the two regions (regions.py)
    # Two-wave search: price the strongest guesses first, then pick the rest from what they showed.
    two_wave: bool = True
    wave1_hubs: int = 12                    # cities in wave 1 (the rest of pass2_hubs go to wave 2)
    wave2_pool: int = 16                    # extra candidates wave 2 chooses from
    wave1_budget_share: float = 0.6         # share of the per-direction request budget wave 1 may use
    rt_split_hubs: int = 3                  # return searches: gateway hubs tried for round-trip splits
    rt_split_fares: int = 15                # cheapest home <-> hub round trips matched per hub
    rt_split_results: int = 10              # round-trip splits shown (at most 3 per hub)
    prior_pool: int = 60                    # geometric candidates considered before trimming
    prior_traffic_weight: str = "linear"    # linear | log  (log stops big hubs crowding out small airports)
    max_candidate_detour: float = 2.0       # memory / route-map candidates may sit outside the corridor
    baseline_max_connections: int = 1
    # Pass 2: live pricing
    leg_max_connections: int = 0            # 1 lets each ticket itself connect (positioning, thin airports)
    max_requests_per_direction: int = 80    # hard cap on paid searches per direction
    # Positioning: cheap hops to the big international gateways of either end's country,
    # even off (or behind) the direct line, e.g. Dallas -> New York -> Europe.
    gateway_slots: int = 4                  # extra split points per direction (0 turns it off)
    gateway_min_pax_m: float = 20.0         # only airports with real long-haul traffic
    gateway_max_detour: float = 1.45        # (A->G + G->B) / (A->B)
    # Nearby airports (opt-in per search): other airports in each end's metro area.
    nearby_airports: int = 2                # alternates per end
    nearby_hubs: int = 5                    # split points that also get tickets from / to alternates
    memory_slack: float = 1.10              # memory estimate may be this much above baseline and still be tried

    # Module C: connection rules (minutes)
    international_mct_surcharge: int = 30   # immigration + customs on a self-transfer
    safety_buffer: int = 15                 # required on top of MCT
    # Stop lengths. A splice is bucketed by how many hub-local calendar days pass
    # between landing and taking off again: 0 = same day, 1 = next day, 2, 3 ...
    same_day_min_layover: int = 4 * 60      # relaxed connections: never rushed, even when MCT is short
    # Quick connections are offered too (tagged, and graded by the risk engine): at least MCT + buffer,
    # and never under these floors.
    quick_min_layover: int = 2 * 60         # same country at the split
    quick_min_layover_international: int = 3 * 60   # immigration and customs between tickets
    same_day_max_layover: int = 12 * 60     # an overnight wait in the airport still counts as same day
    day_stop_max_layover: int = 20 * 60     # land early, leave late the same day: a day in the city
    stopover_min_layover: int = 12 * 60     # a "next day" stop must give a real night, not a 2 am hop
    max_stop_nights: int = 1               # same day or next day; longer stops rarely pay for the hotel

    # Module E
    max_itineraries_per_waypoint: int = 3
    max_results: int = 20                   # per mode

    # Module F
    booking_workers: int = 4
    booking_timeout_seconds: float = 30.0
    booking_max_attempts: int = 2

    price_cache_ttl_seconds: int = 300
    # Speed: each round of price requests waits at most this long, then carries on with what has
    # come back (late answers still land in the cache). The regular fare gets longer: it's essential.
    round_deadline_seconds: float = 15.0
    baseline_deadline_seconds: float = 30.0
    offer_ttl_seconds: int = 30 * 60

    # Launch monetization: flat fee to unlock a splice; splices that don't beat it are hidden
    service_fee_usd: float = 0.0
    min_savings_after_fee_usd: float = 0.0
    hide_visa_blocked: bool = True

    # Pricing (see project doc "Pricing structure"). fee_mode "flat" keeps the flat
    # service_fee_usd above; "savings_share" charges booking costs + a share of the saving,
    # for when Splicer sells the tickets itself. Off (flat, $0) until then.
    fee_mode: str = "flat"                      # flat | savings_share
    fee_savings_share: float = 0.15             # share of the traveller's saving
    fee_per_ticket_usd: float = 3.0             # Duffel order fee, per ticket
    fee_fare_pct: float = 0.01                  # Duffel managed-content fee, share of fare
    fee_card_pct: float = 0.03                  # card processing, share of everything charged
    min_savings_after_fee_pct: float = 0.0      # e.g. 0.10: traveller keeps 10%+ of the regular fare
    min_savings_after_fee_usd_domestic: float = 0.0   # domestic trips; min_savings_after_fee_usd is international

    # Risk engine
    weather_forecast: str = "none"              # none | nws | open-meteo
    open_meteo_api_key: Optional[str] = None
    aerodatabox_api_key: Optional[str] = None   # flight status for the outcome checker
    checkin_credit_usd: float = 5.0             # credit for recording 3+ transfer steps on a trip

    # Alerts, flight-change warnings, stopover kit
    resend_api_key: Optional[str] = None        # email; without it messages wait in the outbox table
    email_from: str = "Splicer <alerts@splicer.ai>"
    public_url: str = "http://localhost:3000"   # links in emails
    alert_request_budget: int = 300             # paid flight searches per price-alert run
    alert_requests_per_check: int = 30          # lean search per watched route
    alert_max_watches_per_email: int = 5
    schedule_check_days: int = 60               # watch booked flights this many days ahead
    scout_request_budget: int = 200             # paid searches per scripts/scout_routes.py run

    # Real saving / "Best overall" (app/value.py): what risk, hassle and time are worth
    value_hour_usd: float = 10.0                # per extra hour of travel, per traveller (students, families)
    value_hassle_usd: float = 3.0               # per ease-score point (not time), per traveller
    value_rescue_share: float = 0.6             # a rescue costs this share of the regular fare
    hotel_affiliate_id: Optional[str] = None    # Booking.com aid for stopover hotel links


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv()
    origins = os.environ.get("CORS_ORIGINS", "http://localhost:3000")
    return Settings(
        duffel_api_token=os.environ.get("DUFFEL_API_TOKEN") or None,
        database_url=os.environ.get("DATABASE_URL") or None,
        stripe_secret_key=os.environ.get("STRIPE_SECRET_KEY") or None,
        ignav_api_key=os.environ.get("IGNAV_API_KEY") or None,
        travelpayouts_token=os.environ.get("TRAVELPAYOUTS_TOKEN") or None,
        travelpayouts_marker=os.environ.get("TRAVELPAYOUTS_MARKER") or None,
        airlabs_api_key=os.environ.get("AIRLABS_API_KEY") or None,
        flight_provider=os.environ.get("SPLICER_FLIGHT_PROVIDER", "auto").lower(),
        store_path=os.environ.get("SPLICER_STORE_PATH", "data/splicer.sqlite3"),
        airports=os.environ.get("SPLICER_AIRPORTS", "auto").lower(),
        fx_live=os.environ.get("SPLICER_FX_LIVE", "1") != "0",
        pass2_hubs=_int("SPLICER_PASS2_HUBS", 20),
        exploration_hubs=_int("SPLICER_EXPLORATION_HUBS", 4),
        hub_slots=_int("SPLICER_HUB_SLOTS", 8),
        detour_decay=_float("SPLICER_DETOUR_DECAY", 0.15),
        region_hub_slots=_int("SPLICER_REGION_HUB_SLOTS", 6),
        two_wave=os.environ.get("SPLICER_TWO_WAVE", "1").lower() not in ("0", "false", "no", "off"),
        wave1_hubs=_int("SPLICER_WAVE1_HUBS", 12),
        gateway_slots=_int("SPLICER_GATEWAY_SLOTS", 4),
        nearby_airports=_int("SPLICER_NEARBY_AIRPORTS", 2),
        nearby_hubs=_int("SPLICER_NEARBY_HUBS", 5),
        rt_split_hubs=_int("SPLICER_RT_SPLIT_HUBS", 3),
        leg_max_connections=_int("SPLICER_LEG_MAX_CONNECTIONS", 1),
        baseline_max_connections=_int("SPLICER_BASELINE_MAX_CONNECTIONS", 2),
        prior_traffic_weight=os.environ.get("SPLICER_PRIOR_TRAFFIC_WEIGHT", "log"),
        max_requests_per_direction=_int("SPLICER_MAX_REQUESTS_PER_DIRECTION", 80),
        service_fee_usd=_float("SPLICER_SERVICE_FEE_USD", 0.0),
        min_savings_after_fee_usd=_float("SPLICER_MIN_SAVINGS_AFTER_FEE_USD", 0.0),
        fee_mode=os.environ.get("SPLICER_FEE_MODE", "flat").lower(),
        fee_savings_share=_float("SPLICER_FEE_SAVINGS_SHARE", 0.15),
        fee_per_ticket_usd=_float("SPLICER_FEE_PER_TICKET_USD", 3.0),
        fee_fare_pct=_float("SPLICER_FEE_FARE_PCT", 0.01),
        fee_card_pct=_float("SPLICER_FEE_CARD_PCT", 0.03),
        min_savings_after_fee_pct=_float("SPLICER_MIN_SAVINGS_AFTER_FEE_PCT", 0.0),
        min_savings_after_fee_usd_domestic=_float("SPLICER_MIN_SAVINGS_AFTER_FEE_USD_DOMESTIC", 0.0),
        weather_forecast=os.environ.get("SPLICER_WEATHER_FORECAST", "none").lower(),
        open_meteo_api_key=os.environ.get("OPEN_METEO_API_KEY") or None,
        aerodatabox_api_key=os.environ.get("AERODATABOX_API_KEY") or None,
        checkin_credit_usd=_float("SPLICER_CHECKIN_CREDIT_USD", 5.0),
        resend_api_key=os.environ.get("RESEND_API_KEY") or None,
        email_from=os.environ.get("SPLICER_EMAIL_FROM", "Splicer <alerts@splicer.ai>"),
        public_url=os.environ.get("SPLICER_PUBLIC_URL", "http://localhost:3000").rstrip("/"),
        alert_request_budget=_int("SPLICER_ALERT_REQUEST_BUDGET", 300),
        alert_requests_per_check=_int("SPLICER_ALERT_REQUESTS_PER_CHECK", 30),
        alert_max_watches_per_email=_int("SPLICER_ALERT_MAX_WATCHES", 5),
        schedule_check_days=_int("SPLICER_SCHEDULE_CHECK_DAYS", 60),
        scout_request_budget=_int("SPLICER_SCOUT_REQUEST_BUDGET", 200),
        value_hour_usd=_float("SPLICER_VALUE_HOUR_USD", 10.0),
        value_hassle_usd=_float("SPLICER_VALUE_HASSLE_USD", 3.0),
        value_rescue_share=_float("SPLICER_VALUE_RESCUE_SHARE", 0.6),
        hotel_affiliate_id=os.environ.get("SPLICER_HOTEL_AFFILIATE_ID") or None,
        cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
        max_waypoints=_int("SPLICER_MAX_WAYPOINTS", 10),
        max_detour_ratio=_float("SPLICER_MAX_DETOUR_RATIO", 1.40),
        safety_buffer=_int("SPLICER_SAFETY_BUFFER_MIN", 15),
        round_deadline_seconds=_float("SPLICER_ROUND_DEADLINE_SECONDS", 15.0),
        baseline_deadline_seconds=_float("SPLICER_BASELINE_DEADLINE_SECONDS", 30.0),
        booking_workers=_int("SPLICER_BOOKING_WORKERS", 4),
    )
