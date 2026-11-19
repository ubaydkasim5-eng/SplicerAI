"""Module C: temporal matching & connection buffer matrix."""
from dataclasses import dataclass
from datetime import timezone
from typing import Iterable, List, Optional
from zoneinfo import ZoneInfo

from .config import Settings
from .data.airports import Airport
from .models import FlightOffer, SpliceMode


@dataclass(frozen=True)
class Connection:
    leg1: FlightOffer
    leg2: FlightOffer
    layover_minutes: int
    mct_minutes: int
    mode: SpliceMode = SpliceMode.express
    stop_nights: int = 0          # 0 same day, 1 next day

    @property
    def buffer_minutes(self) -> int:
        return self.layover_minutes - self.mct_minutes


def self_transfer_mct(origin: Airport, hub: Airport, dest: Airport, settings: Settings) -> int:
    """Minimum connection time for a self-transfer at `hub`, in minutes.

    The airport baseline is raised when either leg crosses a border, because the
    traveller must clear immigration and customs between the two tickets.
    """
    international = origin.country != hub.country or dest.country != hub.country
    return hub.mct_minutes + (settings.international_mct_surcharge if international else 0)


def stop_label(nights: int) -> str:
    return {0: "Same day", 1: "Next day"}.get(nights, f"{nights}-day stop")


def quick_floor(settings: Settings, international: bool) -> int:
    return settings.quick_min_layover_international if international else settings.quick_min_layover


def classify(layover: int, nights: int, floor: int, settings: Settings, international: bool = False) -> Optional[int]:
    """Stop bucket for a layover, or None if it is not a connection Splicer offers.

      same day   >= max(2 h, MCT + buffer), or 3 h when the split crosses a border.
                 Waits under 4 h are "quick connections" and are labelled so; up to 20 h if leg 2 leaves the same
                 calendar day, or up to 12 h if it is an overnight wait in the airport
      N days     leg 2 leaves N hub-local calendar days later (1..max_stop_nights),
                 with at least 12 h on the ground so there is a real night
    """
    if layover < max(floor, quick_floor(settings, international)):
        return None
    if nights == 0:
        return 0 if layover <= settings.day_stop_max_layover else None
    if layover <= settings.same_day_max_layover:
        return 0
    if layover >= settings.stopover_min_layover and nights <= settings.max_stop_nights:
        return nights
    return None


def match_connections(
    leg1_offers: List[FlightOffer],
    leg2_offers: List[FlightOffer],
    mct_minutes: int,
    settings: Settings,
    same_currency_only: bool = True,
    hub_tz: Optional[str] = None,
    allowed_nights: Optional[Iterable[int]] = None,
    international: bool = False,
) -> List[Connection]:
    """Compare every Leg 1 arrival against every Leg 2 departure.

    A pair is kept if Leg 2 leaves after Leg 1 lands with at least MCT + safety
    buffer, and the layover falls in a stop bucket (see `classify`). When the
    traveller asked for specific stop lengths, other buckets are dropped.
    """
    tz = ZoneInfo(hub_tz) if hub_tz else timezone.utc
    allowed = set(allowed_nights) if allowed_nights is not None else None
    floor = mct_minutes + settings.safety_buffer

    out: List[Connection] = []
    for l1 in leg1_offers:
        landed = l1.arrives_at.astimezone(tz).date()
        for l2 in leg2_offers:
            if same_currency_only and l1.currency != l2.currency:
                continue
            layover = int((l2.departs_at - l1.arrives_at).total_seconds() // 60)
            if layover <= 0:              # Leg 2 leaves before Leg 1 lands
                continue
            nights = (l2.departs_at.astimezone(tz).date() - landed).days
            bucket = classify(layover, nights, floor, settings, international)
            if bucket is None or (allowed is not None and bucket not in allowed):
                continue
            mode = SpliceMode.express if bucket == 0 else SpliceMode.stopover
            out.append(Connection(l1, l2, layover, mct_minutes, mode, bucket))
    return out
