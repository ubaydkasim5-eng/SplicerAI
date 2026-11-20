"""Stopover kit: everything a traveller needs for the stop between the two tickets.

Built for the trip page after unlocking:

  entry       can this passport leave the airport here (needed to re-check in),
              plus how many Splicer travellers with the same passport got through
              (and how many were refused): rules confirmed by real trips
  timeline    when you land, when to be back at the airport, roughly how much free time
  hotel       for next-day stops and overnight waits: a hotel search near the
              airport for the right nights (affiliate id optional)
  bags        what to do with a checked bag
  checklist   short to-do list in order

Curated airport facts (left luggage, airside transit hotel, time to the city)
live in app/data/stopover_hubs.csv. It starts empty on purpose: only add facts
that have been checked.
"""
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlencode

from .models import VisaStatus

DATA = Path(__file__).parent / "data" / "stopover_hubs.csv"
BACK_BEFORE_INTERNATIONAL = 180    # minutes before ticket 2 leaves: airline advice for international
BACK_BEFORE_DOMESTIC = 120
GET_OUT_MINUTES = 60               # rough: off the plane, passport control, out the door


def load_facts(path: Optional[Path] = None) -> Dict[str, dict]:
    p = path or DATA
    if not p.exists():
        return {}
    with open(p, newline="", encoding="utf-8") as f:
        return {r["iata"].upper(): r for r in csv.DictReader(f) if r.get("iata")}


def _clock(dt: datetime) -> str:
    return dt.strftime("%a %b %-d, %-I:%M %p").replace("AM", "am").replace("PM", "pm")


def _hm(minutes: int) -> str:
    return f"{minutes // 60} h {minutes % 60} min" if minutes % 60 else f"{minutes // 60} h"


def build(trip: dict, hub, departure_country: Optional[str], visa_checker, verified: dict,
          facts: Dict[str, dict], passengers: int = 1, affiliate_id: Optional[str] = None) -> dict:
    """trip: TripLog.get() output. hub: Airport (name, city, country). verified: TripLog.verified_stops()."""
    l1, l2 = trip["legs"][0], trip["legs"][-1]
    lands = datetime.fromisoformat(l1["arrives_local"])
    leaves = datetime.fromisoformat(l2["departs_local"])
    international_out = departure_country is not None and departure_country != hub.country
    back_before = BACK_BEFORE_INTERNATIONAL if international_out else BACK_BEFORE_DOMESTIC
    back_by = leaves - timedelta(minutes=back_before)
    free = int((back_by - lands).total_seconds() // 60) - GET_OUT_MINUTES
    nights = (leaves.date() - lands.date()).days
    kind = "next_day" if nights >= 1 and free >= 8 * 60 else "overnight_airport" if nights >= 1 else "same_day"

    # Entry
    nat = trip.get("nationality")
    if visa_checker is not None:
        v = visa_checker.check(nat, hub.country)
        entry = {"status": v.status.value if isinstance(v.status, VisaStatus) else str(v.status), "note": v.note}
    else:
        entry = {"status": "unknown", "note": "Check entry rules before you fly"}
    if nat and verified.get("completed"):
        n = verified["completed"]
        entry["verified"] = (f"{n} Splicer traveller{'s' if n != 1 else ''} with a {nat} passport "
                             f"made this stop in {hub.city}")
        if verified.get("entry_refused"):
            entry["verified"] += f"; {verified['entry_refused']} reported being refused entry"
    elif nat and verified.get("entry_refused"):
        entry["verified"] = f"{verified['entry_refused']} Splicer traveller(s) with a {nat} passport " \
                            f"reported being refused entry here"

    timeline = [
        {"label": f"Land in {hub.city}", "at": _clock(lands)},
        {"label": "Be back at the airport for ticket 2 by", "at": _clock(back_by),
         "note": f"{_hm(back_before)} before it leaves" + (" (international flight)" if international_out else "")},
        {"label": f"Ticket 2 leaves {hub.iata}", "at": _clock(leaves)},
    ]

    hotel = None
    if kind in ("next_day", "overnight_airport"):
        q = {"ss": f"{hub.name}", "checkin": lands.date().isoformat(), "checkout": leaves.date().isoformat(),
             "group_adults": max(1, passengers), "no_rooms": 1}
        if affiliate_id:
            q["aid"] = affiliate_id
        hotel = {
            "advice": ("Book a hotel near the airport for the night." if kind == "next_day" else
                       "Long overnight wait: an airport hotel usually beats a night on benches."),
            "nights": nights,
            "search_url": "https://www.booking.com/searchresults.html?" + urlencode(q),
        }

    f = facts.get(hub.iata.upper(), {})
    bags = None
    if trip.get("checked_bag"):
        if (f.get("left_luggage") or "").lower() == "yes":
            bags = f"You collect your bag in {hub.city}. {hub.iata} has left luggage if you don't want to carry it."
        elif kind == "same_day":
            bags = (f"You collect your bag in {hub.city} and take it straight to the ticket-2 check-in desk "
                    "(it can't be checked in more than a few hours early).")
        else:
            bags = f"You collect your bag in {hub.city}; take it with you to the hotel."

    checklist = []
    if entry["status"] == "blocked":
        checklist.append(f"Your passport needs a visa to enter {hub.city}. Without one you can't collect your bags "
                         "and check in for ticket 2. Get the visa before you fly, or choose a different stop.")
    if entry["status"] == "action":
        checklist.append(f"Get your entry document for {hub.country} before you fly: {entry['note']}.")
    if hotel:
        checklist.append(f"Book your hotel for {lands.strftime('%b %-d')} night.")
    checklist.append("Keep both booking references handy: the two airlines can't see each other's booking.")
    checklist.append("Check in online for ticket 2 when it opens (usually 24 h before).")
    checklist.append(f"Be back at {hub.iata} by {_clock(back_by)}.")

    return {
        "kind": kind, "hub": hub.iata, "city": hub.city, "nights": nights,
        "free_minutes": max(free, 0), "entry": entry, "timeline": timeline, "hotel": hotel, "bags": bags,
        "facts": {k: v for k, v in f.items() if k != "iata" and v} or None,
        "checklist": checklist,
    }
