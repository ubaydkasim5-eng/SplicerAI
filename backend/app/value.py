"""Real saving: what a splice is worth once risk and hassle are priced in.

  saving        the price difference after Splicer's fee
- risk cost     chance the trip breaks x what a rescue typically costs
                (a last-minute ticket for the rest of the way: RESCUE_SHARE of the regular fare)
- hassle cost   ease-score deductions other than time (airport nights, 2 am landings,
                re-checking bags, passport control...), at HASSLE_USD per point
- time cost     extra hours vs the regular ticket, at HOUR_USD per hour; on a next-day
                stop the first NIGHT_HOURS are a night's sleep in a bed and cost nothing
= real saving

The "Best overall" sort ranks every option (regular tickets too) by
  price + risk cost + hassle cost + HOUR_USD x hours
so time is weighed the same way for everything, and a split only wins when it
is still cheaper after its risk and hassle are paid for.

The three rates are judgement calls (settings value_*); traveller ratings and
outcomes are what should tune them.
"""
from typing import Callable, Optional

from .convenience import NIGHT_HOURS
from .models import Itinerary, ValueBreakdown


def breakdown(it: Itinerary, baseline_minutes: Optional[int], passengers: int,
              usd_to: Callable[[float], float], hour_usd: float, hassle_usd: float,
              rescue_share: float) -> ValueBreakdown:
    """usd_to: converts a USD amount into the itinerary's currency."""
    saving = it.savings_after_fee if it.service_fee else it.net_savings
    r = it.risk
    chance = r.completion_chance if r.completion_chance is not None else (
        1 - r.miss_chance if r.miss_chance is not None else r.score / 100)
    risk_cost = (1 - chance) * rescue_share * it.direct_price
    c = it.convenience
    hassle_points = (sum(x.points for x in c.factors) - c.time_points) if c else 0
    hassle_cost = usd_to(hassle_points * hassle_usd) * passengers
    extra_h = max(0, it.total_duration_minutes - baseline_minutes) / 60 if baseline_minutes else 0
    if it.stop_nights >= 1:
        extra_h = max(0.0, extra_h - NIGHT_HOURS)
    time_cost = usd_to(extra_h * hour_usd) * passengers
    return ValueBreakdown(
        saving=round(saving, 2), risk_cost=round(risk_cost, 2), hassle_cost=round(hassle_cost, 2),
        time_cost=round(time_cost, 2), real_saving=round(saving - risk_cost - hassle_cost - time_cost, 2),
        effective_price=round(it.spliced_price + it.service_fee + risk_cost + hassle_cost, 2))
