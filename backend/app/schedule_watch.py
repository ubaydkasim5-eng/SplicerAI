"""Flight-change watcher for booked splices.

With two separate tickets, neither airline knows about the other. If the
ticket-1 airline moves its flight two hours later, nobody tells the traveller
that their ticket-2 connection no longer works. Splicer does.

A scheduled job (scripts/watch_schedules.py, daily) looks up both flights of
every upcoming trip and compares the airline's current schedule with the one
booked:

  either flight cancelled                         -> broken
  new gap shorter than the transfer time needed   -> broken
  new gap under transfer time + 60 min            -> tight
  any change of 15+ minutes otherwise             -> changed (still fine)

Each new situation becomes a trip alert (shown on the trip page, emailed if
the traveller left an address), with plain options. The same situation is
never alerted twice.

Uses the same flight-status provider as the outcome checker (AeroDataBox,
untested against the live API); tests use StaticFlightStatus.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from .outcomes import FlightStatus, FlightStatusProvider
from .trips import TripLog

MIN_SHIFT = 15        # minutes; smaller moves are noise
TIGHT_MARGIN = 60     # minutes above the transfer time that still counts as tight


def _fmt(dt: datetime, local_iso: Optional[str]) -> str:
    """Show a new UTC time in the airport's local time, using the booked local offset."""
    try:
        offset = datetime.fromisoformat(local_iso).utcoffset() if local_iso else None
    except ValueError:
        offset = None
    shown = dt.astimezone(timezone(offset)) if offset is not None else dt
    return shown.strftime("%a %b %-d, %-I:%M %p").replace("AM", "am").replace("PM", "pm") + \
        ("" if offset is not None else " UTC")


def judge_change(trip: dict, s1: Optional[FlightStatus], s2: Optional[FlightStatus]) -> Optional[dict]:
    legs = json.loads(trip["legs_json"])
    l1, l2 = legs[0], legs[-1]
    hub = trip["hub"]
    if s1 and s1.status == "cancelled":
        return {"severity": "broken", "kind": "ticket1_cancelled", "fingerprint": "c1",
                "message": f"Ticket 1 ({l1['flight_number']}) has been cancelled by {l1['carrier_name']}."}
    if s2 and s2.status == "cancelled":
        return {"severity": "broken", "kind": "ticket2_cancelled", "fingerprint": "c2",
                "message": f"Ticket 2 ({l2['flight_number']}) has been cancelled by {l2['carrier_name']}."}
    booked_arr = datetime.fromisoformat(trip["leg1_arrives_utc"])
    booked_dep = datetime.fromisoformat(trip["leg2_departs_utc"])
    new_arr = (s1.scheduled_arrival if s1 else None) or booked_arr
    new_dep = (s2.scheduled_departure if s2 else None) or booked_dep
    shift1 = round((new_arr - booked_arr).total_seconds() / 60)
    shift2 = round((new_dep - booked_dep).total_seconds() / 60)
    if abs(shift1) < MIN_SHIFT and abs(shift2) < MIN_SHIFT:
        return None
    gap = round((new_dep - new_arr).total_seconds() / 60)
    needed = trip.get("transfer_minutes") or 120
    parts = []
    if abs(shift1) >= MIN_SHIFT:
        parts.append(f"Ticket 1 ({l1['flight_number']}) now lands in {hub} at {_fmt(new_arr, l1['arrives_local'])} "
                     f"({'+' if shift1 > 0 else '-'}{abs(shift1) // 60} h {abs(shift1) % 60} min).")
    if abs(shift2) >= MIN_SHIFT:
        parts.append(f"Ticket 2 ({l2['flight_number']}) now leaves {hub} at {_fmt(new_dep, l2['departs_local'])} "
                     f"({'+' if shift2 > 0 else '-'}{abs(shift2) // 60} h {abs(shift2) % 60} min).")
    gap_text = f"That leaves {gap // 60} h {gap % 60} min between flights; the transfer needs about " \
               f"{needed // 60} h {needed % 60} min." if gap > 0 else \
               "Ticket 2 now leaves before ticket 1 lands."
    severity = "broken" if gap < needed else "tight" if gap < needed + TIGHT_MARGIN else "changed"
    return {"severity": severity, "kind": "schedule_change",
            "fingerprint": f"{new_arr.isoformat()}|{new_dep.isoformat()}",
            "message": " ".join(parts + [gap_text]), "gap_minutes": gap, "needed_minutes": needed}


def options_for(trip: dict, change: dict, public_url: str) -> List[str]:
    legs = json.loads(trip["legs_json"])
    l1, l2 = legs[0], legs[-1]
    search = (f"{public_url}/?origin={trip['hub']}&destination={trip['destination']}"
              f"&departure_date={(l2['departs_local'] or '')[:10]}")
    if change["severity"] == "changed":
        return ["Nothing to do: your connection still works. We'll tell you if it changes again."]
    out = []
    if change["kind"] == "ticket2_cancelled":
        out.append(f"Ask {l2['carrier_name']} to rebook you on its next flight to {trip['destination']}, "
                   "or take a refund and book a replacement.")
    else:
        changed = l1 if change["kind"] == "ticket1_cancelled" or "Ticket 1" in change["message"] else l2
        out.append(f"Contact {changed['carrier_name']} first: when an airline changes or cancels your flight "
                   "it will usually move you to another flight for free, and in many countries must refund you "
                   "if you don't accept the change. Ask for a flight that keeps your connection.")
    if change["kind"] != "ticket2_cancelled":
        out.append(f"If you can't fix ticket 1, ask {l2['carrier_name']} about moving ticket 2 to a later flight. "
                   "They don't have to, because the tickets are separate, so ask early while it's cheap.")
    out.append(f"Price a replacement ticket from {trip['hub']} to {trip['destination']}: {search}")
    return out


class ScheduleWatcher:
    def __init__(self, trips: TripLog, provider: FlightStatusProvider, notifier=None,
                 public_url: str = "http://localhost:3000", days_ahead: int = 60):
        self.trips, self.provider, self.notifier = trips, provider, notifier
        self.public_url, self.days_ahead = public_url, days_ahead

    def upcoming(self, now: datetime) -> List[dict]:
        out = []
        for t in self.trips.all_rows():
            arr = datetime.fromisoformat(t["leg1_arrives_utc"])
            if now < arr and arr - now <= timedelta(days=self.days_ahead) and t["outcome"] is None:
                out.append(t)
        return out

    async def run(self, now: Optional[datetime] = None) -> dict:
        now = now or datetime.now(timezone.utc)
        counts = {"trips": 0, "alerts": 0, "emailed": 0, "no_data": 0}
        for t in self.upcoming(now):
            counts["trips"] += 1
            legs = json.loads(t["legs_json"])
            l1, l2 = legs[0], legs[-1]
            s1 = await self.provider.status(l1["flight_number"], l1["origin"], (l1["departs_local"] or "")[:10])
            s2 = await self.provider.status(l2["flight_number"], l2["origin"], (l2["departs_local"] or "")[:10])
            if s1 is None and s2 is None:
                counts["no_data"] += 1
                continue
            change = judge_change(t, s1, s2)
            if change is None or self.trips.has_alert(t["id"], change["fingerprint"]):
                continue
            opts = options_for(t, change, self.public_url)
            self.trips.add_alert(t["id"], change["severity"], change["kind"], change["fingerprint"],
                                 change["message"], opts)
            counts["alerts"] += 1
            if self.notifier is not None and t.get("email"):
                head = {"broken": "Action needed", "tight": "Your connection got tighter",
                        "changed": "Flight time changed"}[change["severity"]]
                body = (f"{change['message']}\n\nWhat you can do:\n" + "\n".join(f"- {o}" for o in opts)
                        + f"\n\nYour trip page: {self.public_url}/trip/{t['id']}\n")
                await self.notifier.send(t["email"], f"{head}: {t['origin']} → {t['hub']} → {t['destination']}",
                                         body, "schedule_change", t["id"])
                counts["emailed"] += 1
        return counts
