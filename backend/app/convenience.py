"""Convenience score v1: how much hassle a splice adds compared with the regular ticket.

The risk grade answers "will this work?". This answers "how unpleasant is it?":
a splice can be very safe and still mean a 2 am landing, a night on airport
benches and dragging bags through passport control.

Model: start at 100 and take points off for each source of hassle. Every
deduction carries a plain-English reason so the score is never a black box.

  Extra travel time vs the regular ticket   same day: 3 pts/h after the first hour (max 30)
                                            next day: the first 10 h are the night you'd sleep
                                            anyway; 1.5 pts/h beyond that (max 20)
  Hotel night (next-day stop)               8
  Night in the airport (same-day overnight) 15
  Long daytime wait (8 h+ in the airport)   5
  Landing at the stop 00:00-04:59           8
  Arriving at the destination 00:00-04:59   6
  First flight leaves 00:00-05:59           5
  Each flight more than the regular ticket  5
  Check in again for ticket 2               4   (every self-transfer)
  Collect and re-check a bag                5
  Passport control at the stop              4
  ETA / e-visa / visa on arrival at stop    8   (unknown rule: 3)
  Long transfer (2.5 h+ needed)             4

Labels: 80+ Easy, 65-79 Manageable, 50-64 Tiring, under 50 Hard.

The weights are v1 judgement calls. Travellers rate their stop (1-5) on the
trip page; once there are enough ratings, refit the weights to them.
"""
from datetime import datetime
from typing import List, Optional

from .models import ConvenienceFactor, ConvenienceScore, FlightOffer, Itinerary, VisaStatus

MODEL_VERSION = "convenience-v1"
NIGHT_HOURS = 10        # a planned night in a hotel is rest, not hassle


def _hour(local_iso: Optional[str]) -> Optional[int]:
    try:
        return datetime.fromisoformat(local_iso).hour if local_iso else None
    except ValueError:
        return None


def _date(local_iso: Optional[str]):
    try:
        return datetime.fromisoformat(local_iso).date() if local_iso else None
    except ValueError:
        return None


def _clock(local_iso: str) -> str:
    return datetime.fromisoformat(local_iso).strftime("%-I:%M %p").lower()


def label_for(score: int) -> str:
    return "Easy" if score >= 80 else "Manageable" if score >= 65 else "Tiring" if score >= 50 else "Hard"


def score(it: Itinerary, baseline: Optional[FlightOffer], hub_city: str, checked_bag: bool,
          passport_control: bool) -> ConvenienceScore:
    l1, l2 = it.legs[0], it.legs[-1]
    f: List[ConvenienceFactor] = []

    flags = {"airport_night": False, "time_points": 0}

    def take(points: float, label: str, time: bool = False) -> None:
        if points > 0:
            f.append(ConvenienceFactor(label=label, points=round(points)))
            if time:
                flags["time_points"] += round(points)

    extra = it.total_duration_minutes - baseline.duration_minutes if baseline else 0
    hours = max(extra, 0) / 60
    if it.stop_nights >= 1:
        awake = max(hours - NIGHT_HOURS, 0)
        take(min(1.5 * awake, 20),
             f"{hours:.0f} h longer than the regular ticket; {awake:.0f} h of that is beyond a night's sleep in {hub_city}",
             time=True)
        take(8, f"Hotel night in {hub_city} (not included in the price)")
    else:
        take(min(3 * max(hours - 1, 0), 30), f"{hours:.0f} h longer than the regular ticket", time=True)
        if _date(l1.arrives_local) and _date(l1.arrives_local) != _date(l2.departs_local):
            take(15, f"Overnight wait in {hub_city} airport")
            flags["airport_night"] = True
        elif it.layover_minutes >= 8 * 60:
            take(5, f"{it.layover_minutes // 60} h wait in {hub_city}")

    h = _hour(l1.arrives_local)
    if h is not None and h < 5:
        take(8, f"Land in {hub_city} at {_clock(l1.arrives_local)}")
    h = _hour(l2.arrives_local)
    if h is not None and h < 5:
        take(6, f"Arrive at your destination at {_clock(l2.arrives_local)}")
    h = _hour(l1.departs_local)
    if h is not None and h < 6:
        take(5, f"First flight leaves at {_clock(l1.departs_local)}")

    flights = sum(leg.stops + 1 for leg in it.legs)
    regular = baseline.stops + 1 if baseline else flights
    if flights > regular:
        take(5 * (flights - regular), f"{flights} flights instead of {regular}")

    take(4, f"Check in again for ticket 2 in {hub_city}")
    if checked_bag:
        take(5, f"Collect your bag in {hub_city} and check it in again")
    if passport_control:
        take(4, f"Go through passport control in {hub_city}")
    if it.visa is not None:
        if it.visa.status == VisaStatus.action:
            take(8, it.visa.note)
        elif it.visa.status == VisaStatus.unknown and it.visa.requirement is None and "nationality" not in it.visa.note:
            take(3, "Entry rule at the stop not confirmed")
    if it.risk.transfer_minutes and it.risk.transfer_minutes >= 150:
        take(4, f"Transfer takes about {it.risk.transfer_minutes // 60} h {it.risk.transfer_minutes % 60} min")

    total = max(0, min(100, 100 - sum(x.points for x in f)))
    per_hour = round(it.net_savings / hours, 2) if hours >= 0.5 and it.net_savings > 0 else None
    return ConvenienceScore(score=total, label=label_for(total), extra_minutes=extra,
                            saving_per_extra_hour=per_hour,
                            factors=sorted(f, key=lambda x: -x.points), model=MODEL_VERSION, **flags)
