"""Runtime configuration, read once from environment variables."""
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import List, Optional


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    duffel_api_token: Optional[str] = None
    database_url: Optional[str] = None
    stripe_secret_key: Optional[str] = None
    cors_origins: List[str] = field(default_factory=lambda: ["http://localhost:3000"])

    # Module B: corridor geometry
    corridor_width_ratio: float = 0.25      # half-width as a fraction of A->B distance
    corridor_min_half_width_km: float = 250.0
    corridor_max_half_width_km: float = 2500.0
    max_detour_ratio: float = 1.40          # (A->H + H->B) / (A->B)
    min_endpoint_distance_km: float = 200.0  # excludes same-metro airports as waypoints
    max_waypoints: int = 10

    # Module C: connection rules (minutes)
    international_mct_surcharge: int = 30   # immigration + customs on a self-transfer
    safety_buffer: int = 15                 # required on top of MCT
    max_layover: int = 10 * 60
    stopover_min_layover: int = 8 * 60
    stopover_max_layover: int = 72 * 60

    # Module E
    max_itineraries_per_waypoint: int = 3
    max_results: int = 20

    # Module F
    booking_workers: int = 4
    booking_timeout_seconds: float = 30.0
    booking_max_attempts: int = 2

    price_cache_ttl_seconds: int = 300
    offer_ttl_seconds: int = 30 * 60


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    origins = os.environ.get("CORS_ORIGINS", "http://localhost:3000")
    return Settings(
        duffel_api_token=os.environ.get("DUFFEL_API_TOKEN") or None,
        database_url=os.environ.get("DATABASE_URL") or None,
        stripe_secret_key=os.environ.get("STRIPE_SECRET_KEY") or None,
        cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
        max_waypoints=_int("SPLICER_MAX_WAYPOINTS", 10),
        max_detour_ratio=_float("SPLICER_MAX_DETOUR_RATIO", 1.40),
        safety_buffer=_int("SPLICER_SAFETY_BUFFER_MIN", 15),
        booking_workers=_int("SPLICER_BOOKING_WORKERS", 4),
    )
