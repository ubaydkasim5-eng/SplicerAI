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
    detour_decay: float = 0.08              # each extra 8% of detour divides a waypoint's score by e
    min_endpoint_distance_km: float = 200.0  # excludes same-metro airports as waypoints
    max_waypoints: int = 10
    full_frequency_weekly: int = 21         # a waypoint needs 3 flights/day on its thinner leg for full weight

    # Pass 1: shortlist built for free from fare memory, route map and geometry
    pass2_hubs: int = 10                    # finalists priced live (strategy: 15-25 with real data)
    exploration_hubs: int = 3               # of those, slots kept for airports with no price history
    hub_slots: int = 8                      # slots for major hubs off the great circle (at most 40% of the list)
    hub_min_pax_m: float = 30.0             # "major hub": measured traffic of at least this (million pax / year)
    hub_detour_decay: float = 0.40          # long-haul connections tolerate detours: much gentler than detour_decay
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
    memory_slack: float = 1.10              # memory estimate may be this much above baseline and still be tried

    # Module C: connection rules (minutes)
    international_mct_surcharge: int = 30   # immigration + customs on a self-transfer
    safety_buffer: int = 15                 # required on top of MCT
    # Stop lengths. A splice is bucketed by how many hub-local calendar days pass
    # between landing and taking off again: 0 = same day, 1 = next day, 2, 3 ...
    same_day_min_layover: int = 4 * 60      # never rushed, even when MCT is short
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
    offer_ttl_seconds: int = 30 * 60

    # Launch monetization: flat fee to unlock a splice; splices that don't beat it are hidden
    service_fee_usd: float = 0.0
    min_savings_after_fee_usd: float = 0.0
    hide_visa_blocked: bool = True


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
        rt_split_hubs=_int("SPLICER_RT_SPLIT_HUBS", 3),
        leg_max_connections=_int("SPLICER_LEG_MAX_CONNECTIONS", 1),
        baseline_max_connections=_int("SPLICER_BASELINE_MAX_CONNECTIONS", 2),
        prior_traffic_weight=os.environ.get("SPLICER_PRIOR_TRAFFIC_WEIGHT", "log"),
        max_requests_per_direction=_int("SPLICER_MAX_REQUESTS_PER_DIRECTION", 80),
        service_fee_usd=_float("SPLICER_SERVICE_FEE_USD", 0.0),
        min_savings_after_fee_usd=_float("SPLICER_MIN_SAVINGS_AFTER_FEE_USD", 0.0),
        cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
        max_waypoints=_int("SPLICER_MAX_WAYPOINTS", 10),
        max_detour_ratio=_float("SPLICER_MAX_DETOUR_RATIO", 1.40),
        safety_buffer=_int("SPLICER_SAFETY_BUFFER_MIN", 15),
        booking_workers=_int("SPLICER_BOOKING_WORKERS", 4),
    )
