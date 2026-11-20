"""What actually happened to unlocked trips, from flight-status data.

Travellers are asked "did you make it?" on their trip page; that answer always
wins. For trips without an answer, the checker looks up both flights a few
hours after ticket 2 was due to leave and infers the outcome:

  ticket 1 cancelled                         -> ticket1_cancelled
  ticket 2 cancelled                         -> ticket2_cancelled
  ticket 1 diverted                          -> other
  ticket 1 landed with less time before ticket 2
      than the transfer needed               -> missed_connection
  ticket 1 landed in time, ticket 2 flew     -> completed

Inferred outcomes are marked with source "flight_status" so they can be
weighed separately from travellers' own answers.

Provider: AeroDataBox flight status (needs AERODATABOX_API_KEY). The adapter is
not exercised by the test-suite; tests use StaticFlightStatus.
"""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import httpx


@dataclass(frozen=True)
class FlightStatus:
    status: str                                  # scheduled | departed | arrived | cancelled | diverted | unknown
    actual_arrival: Optional[datetime] = None    # UTC
    actual_departure: Optional[datetime] = None  # UTC
    scheduled_departure: Optional[datetime] = None   # UTC, the airline's current schedule
    scheduled_arrival: Optional[datetime] = None     # UTC


class FlightStatusProvider:
    name = "none"

    async def status(self, flight_number: str, origin: str, local_date: str) -> Optional[FlightStatus]:
        return None


class StaticFlightStatus(FlightStatusProvider):
    """Fixed answers keyed by (flight_number, origin), for tests and demos."""
    name = "static"

    def __init__(self, answers: Dict[tuple, FlightStatus]):
        self.answers = answers

    async def status(self, flight_number, origin, local_date):
        return self.answers.get((flight_number, origin))


def _utc(block) -> Optional[datetime]:
    if not isinstance(block, dict):
        return None
    raw = block.get("utc") or block.get("Utc")
    if not raw:
        return None
    raw = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw if "+" in raw[10:] else raw + "+00:00")
    except ValueError:
        return None
    return dt.astimezone(timezone.utc)


class AeroDataBoxStatus(FlightStatusProvider):
    """AeroDataBox 'flight status by number and date' (RapidAPI host). Not run in tests."""
    name = "AeroDataBox"

    def __init__(self, api_key: str, host: str = "aerodatabox.p.rapidapi.com"):
        self.host = host
        self.client = httpx.AsyncClient(timeout=15.0, headers={"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": host})

    async def status(self, flight_number, origin, local_date):
        number = re.sub(r"\s+", "", flight_number or "")
        try:
            r = await self.client.get(f"https://{self.host}/flights/number/{number}/{local_date}",
                                      params={"withAircraftImage": "false", "withLocation": "false"})
            if r.status_code != 200:
                return None
            flights = r.json()
        except (httpx.HTTPError, json.JSONDecodeError):
            return None
        if isinstance(flights, dict):
            flights = [flights]
        match = next((f for f in flights
                      if (f.get("departure", {}).get("airport", {}) or {}).get("iata") == origin), None)
        if match is None:
            return None
        raw = (match.get("status") or "").lower()
        status = ("cancelled" if raw.startswith("cancel") else "diverted" if raw.startswith("divert")
                  else "arrived" if raw in ("arrived", "approaching") else "departed" if raw in ("departed", "enroute")
                  else "scheduled" if raw in ("expected", "checkin", "boarding", "gateclosed", "delayed")
                  else "unknown")
        arr, dep = match.get("arrival", {}) or {}, match.get("departure", {}) or {}
        actual_arr = _utc(arr.get("runwayTime")) or _utc(arr.get("actualTime")) or (
            _utc(arr.get("revisedTime")) if status == "arrived" else None)
        actual_dep = _utc(dep.get("runwayTime")) or _utc(dep.get("actualTime")) or (
            _utc(dep.get("revisedTime")) if status in ("departed", "arrived") else None)
        return FlightStatus(status, actual_arr, actual_dep,
                            scheduled_departure=_utc(dep.get("scheduledTime")),
                            scheduled_arrival=_utc(arr.get("scheduledTime")))


def judge(trip: dict, s1: Optional[FlightStatus], s2: Optional[FlightStatus]) -> Optional[tuple]:
    """(outcome, detail) from the two flights' statuses, or None when it can't be told yet."""
    if s1 and s1.status == "cancelled":
        return "ticket1_cancelled", "Ticket 1 was cancelled"
    if s2 and s2.status == "cancelled":
        return "ticket2_cancelled", "Ticket 2 was cancelled"
    if s1 and s1.status == "diverted":
        return "other", "Ticket 1 was diverted"
    if not (s1 and s1.actual_arrival and s2 and s2.status in ("departed", "arrived")):
        return None
    leg2_dep = s2.actual_departure or datetime.fromisoformat(trip["leg2_departs_utc"])
    scheduled_dep = datetime.fromisoformat(trip["leg2_departs_utc"])
    # The traveller had to be ready by the scheduled departure minus the transfer time;
    # a late ticket 2 only helps if it was known in time, so use the scheduled time.
    needed = timedelta(minutes=trip.get("transfer_minutes") or 120)
    spare = (min(leg2_dep, scheduled_dep) - s1.actual_arrival) - needed
    late = int((s1.actual_arrival - datetime.fromisoformat(trip["leg1_arrives_utc"])).total_seconds() // 60)
    if spare < timedelta(0):
        return "missed_connection", f"Ticket 1 landed {late} min late; {int(-spare.total_seconds() // 60)} min short"
    return "completed", f"Ticket 1 landed {late:+d} min vs schedule; ticket 2 flew"


class OutcomeChecker:
    def __init__(self, trips, predictions, provider: FlightStatusProvider):
        self.trips = trips
        self.predictions = predictions
        self.provider = provider

    async def run(self, now: Optional[datetime] = None) -> dict:
        counts = {"checked": 0, "recorded": 0, "pending": 0}
        ts = (now or datetime.now(timezone.utc)).timestamp()
        for t in self.trips.awaiting_outcome(ts):
            legs = json.loads(t["legs_json"])
            l1, l2 = legs[0], legs[-1]
            s1 = await self.provider.status(l1["flight_number"], l1["origin"], (l1["departs_local"] or "")[:10])
            s2 = await self.provider.status(l2["flight_number"], l2["origin"], (l2["departs_local"] or "")[:10])
            counts["checked"] += 1
            if s1:
                self.trips.note_actual_arrival(t["id"], s1.actual_arrival)
            verdict = judge(t, s1, s2)
            if verdict is None:
                counts["pending"] += 1
                continue
            self.trips.report_outcome(t["id"], verdict[0], verdict[1], source="flight_status",
                                      predictions=self.predictions)
            counts["recorded"] += 1
        return counts
