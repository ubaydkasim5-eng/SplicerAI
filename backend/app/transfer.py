"""How long a self-transfer really takes, built from its parts.

On a self-transfer the traveller has to do everything an airline connection
does for them:

  1. get off the plane                  longer off a wide-body long-haul flight
  2. clear passport control             only when arriving from another country;
                                        waits by airport, hour and citizen/visitor
  3. collect checked bags               only when travelling with a checked bag
  4. walk to departures                 terminal changes, trains between terminals
  5. be ready for ticket 2              with a bag: the check-in / bag-drop cutoff
                                        (usually 60 min before international and
                                        45 min before domestic departures);
                                        carry-on only: security, then the gate
                                        closing about 20 min before departure

Each part has a typical time and a slow time (a bad but plausible day, roughly
the 90th percentile). The risk model checks the connection against both.

Data, most specific first:
  * Splicer travellers' own check-ins at that airport (trips.ObservedTransfers),
                                     once enough trips have been recorded
  * app/data/transfer_waits.csv.gz  passport-control waits by airport and hour,
                                     built from CBP Airport Wait Times by
                                     scripts/build_transfer_waits.py (US airports)
  * app/data/transfer_hubs.csv      per-airport estimates (immigration, security,
                                     walking time, check-in cutoffs). Researched
                                     values go here, one row per airport.
  * the "*" row of transfer_hubs.csv, then the defaults below
"""
import csv
import gzip
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .data.airports import Airport
from .models import FlightOffer

DATA = Path(__file__).parent / "data"
WAITS = DATA / "transfer_waits.csv.gz"
HUBS = DATA / "transfer_hubs.csv"

LONG_HAUL_MINUTES = 6 * 60      # flights this long are assumed to be wide-body aircraft
GATE_CLOSE_MINUTES = 20


@dataclass(frozen=True)
class HubFacts:
    """Per-airport estimates, minutes. (typical, slow) pairs."""
    immigration: Tuple[int, int] = (30, 60)
    security: Tuple[int, int] = (20, 40)
    walk: Tuple[int, int] = (15, 25)
    bags: Tuple[int, int] = (25, 45)
    cutoff_international: int = 60
    cutoff_domestic: int = 45
    basis: str = "general estimate"


DEFAULT = HubFacts()


@dataclass(frozen=True)
class TransferPart:
    label: str
    typical: int
    slow: int


@dataclass(frozen=True)
class TransferEstimate:
    parts: Tuple[TransferPart, ...]
    international_arrival: bool
    basis: str

    @property
    def typical(self) -> int:
        return sum(p.typical for p in self.parts)

    @property
    def slow(self) -> int:
        return sum(p.slow for p in self.parts)


def _pair(row: dict, key: str, fallback: Tuple[int, int]) -> Tuple[int, int]:
    a, b = (row.get(f"{key}_typical") or "").strip(), (row.get(f"{key}_slow") or "").strip()
    if not a:
        return fallback
    t = int(float(a))
    return t, int(float(b)) if b else max(t, fallback[1])


class TransferData:
    """Wait-time table and per-airport estimates. Missing files mean general estimates."""

    def __init__(self, waits: Path = WAITS, hubs: Path = HUBS, observed=None):
        self.waits_path, self.hubs_path = waits, hubs
        self.observed = observed          # trips.ObservedTransfers, or None
        self.waits: Dict[str, Tuple[int, int, int]] = {}
        self.hubs: Dict[str, HubFacts] = {}
        self.default = DEFAULT
        self.loaded = False

    def load(self) -> "TransferData":
        if self.loaded:
            return self
        self.loaded = True
        if self.waits_path.exists():
            with gzip.open(self.waits_path, "rt", newline="") as f:
                for r in csv.DictReader(f):
                    self.waits[r["key"]] = (int(r["typical"]), int(r["slow"]), int(r["n"]))
        if self.hubs_path.exists():
            with open(self.hubs_path, newline="") as f:
                for r in csv.DictReader(line for line in f if not line.startswith("#")):
                    code = r["iata"].strip().upper()
                    base = self.hubs.get("*", DEFAULT)
                    facts = HubFacts(
                        immigration=_pair(r, "immigration", base.immigration),
                        security=_pair(r, "security", base.security),
                        walk=_pair(r, "walk", base.walk),
                        bags=_pair(r, "bags", base.bags),
                        cutoff_international=int(r.get("cutoff_international") or base.cutoff_international),
                        cutoff_domestic=int(r.get("cutoff_domestic") or base.cutoff_domestic),
                        basis=(r.get("source") or "").strip() or ("general estimate" if code == "*" else f"estimate for {code}"),
                    )
                    self.hubs[code] = facts
            self.default = self.hubs.get("*", DEFAULT)
        return self

    def facts(self, iata: str) -> HubFacts:
        self.load()
        return self.hubs.get(iata, self.default)

    def passport_wait(self, iata: str, hour: Optional[int], group: str) -> Optional[Tuple[int, int, str]]:
        """(typical, slow, basis) from recorded waits, by hour if there is enough data."""
        self.load()
        tries = []
        if hour is not None:
            tries.append((f"imm|{iata}|{hour:02d}|{group}", f"{iata} passport control around {hour:02d}:00"))
        tries.append((f"imm|{iata}|*|{group}", f"{iata} passport control, all hours"))
        for key, basis in tries:
            hit = self.waits.get(key)
            if hit and hit[2] >= 10:
                return hit[0], hit[1], basis
        return None


def estimate(
    data: TransferData,
    leg1: FlightOffer,
    leg2: FlightOffer,
    hub: Airport,
    arrival_country: Optional[str],
    departure_country: Optional[str],
    checked_bag: bool,
    nationality: Optional[str],
) -> TransferEstimate:
    """Minutes from landing on ticket 1 to the last moment the traveller can be ready for ticket 2.

    `arrival_country` is where ticket 1's last flight comes from, `departure_country`
    where ticket 2 goes. Unknown countries count as international (the cautious choice).
    """
    facts = data.facts(hub.iata)
    parts: List[TransferPart] = []
    basis = facts.basis
    seen = []

    def observed(step: str, group: str = "*"):
        hit = data.observed.get(hub.iata, step, group) if data.observed is not None else None
        if hit:
            seen.append(hit.n)
        return (hit.typical, hit.slow) if hit else None

    wide = leg1.duration_minutes >= LONG_HAUL_MINUTES
    parts.append(TransferPart("Getting off the plane", 20 if wide else 10, 30 if wide else 15))

    international_arrival = arrival_country != hub.country
    if international_arrival:
        group = "citizen" if nationality and nationality.upper() == hub.country else "visitor"
        hour = leg1.arrives_at.astimezone(ZoneInfo(hub.tz)).hour if hub.tz else None
        own = observed("passport", group)
        recorded = None if own else data.passport_wait(hub.iata, hour, group)
        if own:
            t, s = own
        elif recorded:
            t, s, basis = recorded
        else:
            t, s = facts.immigration
        parts.append(TransferPart("Passport control", t, s))

    if checked_bag:
        parts.append(TransferPart("Collecting your bags", *(observed("bags") or facts.bags)))

    parts.append(TransferPart("Getting to departures", *(observed("walk") or facts.walk)))

    international_departure = departure_country != hub.country
    if checked_bag:
        cutoff = facts.cutoff_international if international_departure else facts.cutoff_domestic
        parts.append(TransferPart("Check-in closes before ticket 2 leaves", cutoff, cutoff))
    else:
        sec_t, sec_s = observed("security") or facts.security
        parts.append(TransferPart("Security and boarding", sec_t + GATE_CLOSE_MINUTES, sec_s + GATE_CLOSE_MINUTES))

    if seen:
        basis = f"Splicer travellers' own check-ins at {hub.iata} (up to {max(seen)} trips)"
    return TransferEstimate(tuple(parts), international_arrival, basis)
