"""Historical delays from free US government data (BTS), with fallbacks.

The risk that matters for a self-transfer is "will the flight into the
connection arrive later than my buffer?". BTS records every US domestic flight
by the large US airlines, so for those we can answer that from the last 12
months: e.g. "AA2341 DFW-JFK arrived more than 90 min late, was cancelled or
diverted on 6% of 1,180 flights".

Lookups go from most to least specific and stop at the first key with enough
flights: this flight number, the same number on any airline (regional flights
report under the operating airline), the airline on this route at this hour,
the airline on this route, any airline on this route, the departure airport.
Flights outside the table (international, foreign airlines) fall back to the
flat industry default.

The table is built by scripts/build_ontime.py into app/data/ontime_us.csv.gz.
"""
import csv
import gzip
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import FlightOffer
from .providers.services import OnTimeProvider

TABLE = Path(__file__).parent / "data" / "ontime_us.csv.gz"
THRESHOLDS = [15, 30, 45, 60, 90, 120, 180, 240]
MIN_SAMPLE = {"flight": 20, "number": 20, "hour": 30, "route": 30, "any": 40, "airport": 200}


@dataclass(frozen=True)
class DelayStats:
    """How a flight (or its best stand-in) has performed. Rates are of all scheduled flights."""
    basis: str            # "AA2341 DFW-JFK" | "American, DFW-JFK around 07:00" | ...
    level: str            # flight | number | hour | route | any | airport
    period: str           # "Sep 2025 to Aug 2026"
    n: int
    cancelled: float
    diverted: float
    late: Tuple[float, ...]   # share arriving more than THRESHOLDS[i] minutes late

    @property
    def on_time_rate(self) -> float:
        """DOT definition: arrived within 15 minutes, not cancelled or diverted."""
        return max(0.0, 1.0 - self.late[0] - self.cancelled - self.diverted)

    def late_over(self, minutes: float) -> float:
        """Share arriving more than `minutes` late, interpolated between the stored thresholds."""
        t, p = THRESHOLDS, self.late
        if minutes <= t[0]:
            # Below 15 min we have no detail: assume about half of flights land after schedule.
            return p[0] + (0.5 - p[0]) * max(0.0, (t[0] - minutes) / t[0]) if p[0] < 0.5 else p[0]
        for i in range(1, len(t)):
            if minutes <= t[i]:
                lo, hi = p[i - 1], p[i]
                frac = (minutes - t[i - 1]) / (t[i] - t[i - 1])
                if lo > 0 and hi > 0:
                    return math.exp(math.log(lo) + frac * (math.log(hi) - math.log(lo)))
                return lo + frac * (hi - lo)
        # Past 4 hours: halve every further two hours.
        return p[-1] * 0.5 ** ((minutes - t[-1]) / 120)

    def miss_chance(self, buffer_minutes: float) -> float:
        """Chance the connection breaks: cancelled, diverted, or later than the buffer."""
        return min(1.0, self.cancelled + self.diverted + self.late_over(max(0.0, buffer_minutes)))


class DelayTable:
    def __init__(self, path: Path = TABLE):
        self.path = path
        self.rows: Dict[str, Tuple[int, int, int, Tuple[int, ...]]] = {}
        self._period = ""
        self.loaded = False

    @property
    def period(self) -> str:
        return self.load()._period

    def load(self) -> "DelayTable":
        if self.loaded:
            return self
        self.loaded = True
        if not self.path.exists():
            return self
        with gzip.open(self.path, "rt", newline="") as f:
            r = csv.reader(f)
            head = next(r)[0]
            m = re.search(r"(\d{4})-(\d{2})-\d{2}\.\.(\d{4})-(\d{2})-\d{2}", head)
            if m:
                months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
                self._period = (f"{months[int(m.group(2)) - 1]} {m.group(1)} to "
                               f"{months[int(m.group(4)) - 1]} {m.group(3)}")
            next(r)
            for row in r:
                n, c, d = int(row[1]), int(row[2]), int(row[3])
                self.rows[row[0]] = (n, c, d, tuple(int(x) for x in row[4:]))
        return self

    def __len__(self) -> int:
        return len(self.load().rows)

    def stats(self, key: str, level: str, basis: str) -> Optional[DelayStats]:
        row = self.load().rows.get(key)
        if not row or row[0] < MIN_SAMPLE[level]:
            return None
        n, c, d, late = row
        return DelayStats(basis=basis, level=level, period=self.period, n=n,
                          cancelled=c / n, diverted=d / n, late=tuple(x / n for x in late))


def _number(flight_number: str, carrier: str) -> str:
    """"AA0234" -> "234": drop the airline code, keep the digits."""
    s = (flight_number or "").upper().strip()
    if carrier and s.startswith(carrier.upper()):
        s = s[len(carrier):]
    digits = re.sub(r"\D", "", s)
    return digits.lstrip("0") or digits


def arriving_flight(offer: FlightOffer) -> Tuple[str, str, str, str, Optional[str]]:
    """(carrier, number, origin, dest, local departure hour) of the flight that lands at the connection.

    For a ticket with stops that's its last segment: we know where it leaves from (the last
    connection) but not its number or time, so only route-level history can be used.
    """
    if offer.stops == 0 or not offer.via:
        hour = offer.departs_local[11:13] if len(offer.departs_local) >= 13 else None
        return offer.carrier_code, _number(offer.flight_number, offer.carrier_code), offer.origin, offer.destination, hour
    if offer.final_flight:
        hour = (offer.final_departs_local or "")[11:13] or None
        carrier = offer.final_flight[:2]
        return carrier, _number(offer.final_flight, carrier), offer.via[-1], offer.destination, hour
    carrier = offer.carriers[-1].code if offer.carriers else offer.carrier_code
    return carrier, "", offer.via[-1], offer.destination, None


def lookup(table: DelayTable, offer: FlightOffer, domestic=None) -> Optional[DelayStats]:
    """Best available history for the flight landing at the connection.

    `domestic(o, d)` says whether a route is inside the US; BTS only covers those, so an
    international flight never borrows a US airport's record.
    """
    carrier, number, o, d, hour = arriving_flight(offer)
    if domestic is not None and not domestic(o, d):
        return None
    name = next((c.name for c in offer.carriers if c.code == carrier), None) or (
        offer.carrier_name if carrier == offer.carrier_code else carrier)
    tries: List[Tuple[str, str, str]] = []
    if number:
        tries.append((f"flight|{carrier}|{number}|{o}|{d}", "flight", f"{carrier}{number} {o}-{d}"))
        tries.append((f"number|*|{number}|{o}|{d}", "number", f"{carrier}{number} {o}-{d}"))
    if hour:
        tries.append((f"hour|{carrier}|{o}|{d}|{hour}", "hour", f"{name} flights {o}-{d} leaving around {hour}:00"))
    tries += [
        (f"route|{carrier}|{o}|{d}", "route", f"{name} flights {o}-{d}"),
        (f"any|*|{o}|{d}", "any", f"all flights {o}-{d}"),
        (f"airport|{o}", "airport", f"all departures from {o}"),
    ]
    for key, level, basis in tries:
        s = table.stats(key, level, basis)
        if s:
            return s
    return None


class HistoricalOnTimeProvider(OnTimeProvider):
    """BTS history where we have it, a flat default everywhere else."""

    def __init__(self, table: Optional[DelayTable] = None, fallback: Optional[OnTimeProvider] = None,
                 airports: Optional[dict] = None):
        from .providers.services import DefaultOnTimeProvider
        self.table = table or DelayTable()
        self.fallback = fallback or DefaultOnTimeProvider()
        self.airports = airports

    def _domestic(self, o: str, d: str) -> bool:
        if self.airports is None:
            return True
        a, b = self.airports.get(o), self.airports.get(d)
        us = ("US", "PR", "VI", "GU", "AS", "MP")
        return bool(a and b and a.country in us and b.country in us)

    @property
    def name(self) -> str:
        n = len(self.table)
        return f"BTS US history ({self.table.period}, {n:,} keys) + {self.fallback.name}" if n else self.fallback.name

    async def history(self, offer: FlightOffer):
        s = lookup(self.table, offer, self._domestic)
        if s is not None:
            return s.on_time_rate, s
        return await self.fallback.on_time_rate(offer), None

    async def on_time_rate(self, offer: FlightOffer) -> float:
        return (await self.history(offer))[0]
