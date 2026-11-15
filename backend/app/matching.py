"""Module C: temporal matching & connection buffer matrix."""
from dataclasses import dataclass
from typing import List

from .config import Settings
from .data.airports import Airport
from .models import FlightOffer


@dataclass(frozen=True)
class Connection:
    leg1: FlightOffer
    leg2: FlightOffer
    layover_minutes: int
    mct_minutes: int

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


def match_connections(
    leg1_offers: List[FlightOffer],
    leg2_offers: List[FlightOffer],
    mct_minutes: int,
    settings: Settings,
    stopover_mode: bool = False,
) -> List[Connection]:
    """Compare every Leg 1 arrival against every Leg 2 departure.

    A pair survives only if Leg 2 departs after Leg 1 lands and the layover is at
    least MCT + safety buffer and no longer than the mode's maximum. Stopover mode
    additionally demands a long layover so the waypoint is a visit, not a dash.
    """
    min_layover = mct_minutes + settings.safety_buffer
    max_layover = settings.max_layover
    if stopover_mode:
        min_layover = max(min_layover, settings.stopover_min_layover)
        max_layover = settings.stopover_max_layover

    out: List[Connection] = []
    for l1 in leg1_offers:
        for l2 in leg2_offers:
            if l1.currency != l2.currency:
                continue
            delta = l2.departs_at - l1.arrives_at
            layover = int(delta.total_seconds() // 60)
            if layover <= 0:              # Leg 2 leaves before Leg 1 lands
                continue
            if layover < min_layover or layover > max_layover:
                continue
            out.append(Connection(l1, l2, layover, mct_minutes))
    return out
