"""What Splicer charges for a splice.

Two modes (Settings.fee_mode):

  flat            the launch setting: a flat service_fee_usd per splice (0 today).
  savings_share   for when Splicer sells the tickets itself:

                    fee = booking costs + share x traveller's saving

                  booking costs = Duffel order fee per ticket
                                + Duffel managed-content fee (share of fare)
                                + card processing on everything charged (fare + fee)

A splice is only shown if the traveller still keeps at least the minimum saving
after the fee: min_savings_after_fee_usd (international) or ..._domestic, and
min_savings_after_fee_pct of the regular fare, whichever is larger.

All amounts are integer cents in the trip's currency; `usd_to` converts dollar
settings into it.
"""
import math
from typing import Callable

from .config import Settings


def fee_cents(s: Settings, tickets_cents: int, savings_cents: int, tickets: int,
              usd_to: Callable[[int], int]) -> int:
    if s.fee_mode != "savings_share":
        return usd_to(int(round(s.service_fee_usd * 100))) if s.service_fee_usd else 0
    per_ticket = usd_to(int(round(s.fee_per_ticket_usd * 100))) * tickets
    share = max(0, savings_cents) * s.fee_savings_share
    # Card processing is charged on the fee too, so solve fee = (costs + share + card% x tickets) / (1 - card%).
    before_card = per_ticket + tickets_cents * (s.fee_fare_pct + s.fee_card_pct) + share
    return int(math.ceil(before_card / (1 - s.fee_card_pct)))


def min_after_fee_cents(s: Settings, baseline_cents: int, domestic: bool, usd_to: Callable[[int], int]) -> int:
    usd = s.min_savings_after_fee_usd_domestic if domestic else s.min_savings_after_fee_usd
    floor = usd_to(int(round(usd * 100))) if usd else 0
    pct = int(round(baseline_cents * s.min_savings_after_fee_pct))
    return max(floor, pct)


def active(s: Settings) -> bool:
    """True when fees or minimum-saving rules can hide a splice."""
    return bool(s.fee_mode == "savings_share" or s.service_fee_usd or s.min_savings_after_fee_usd
                or s.min_savings_after_fee_usd_domestic or s.min_savings_after_fee_pct)
