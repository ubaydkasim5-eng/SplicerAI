"""Trips travellers actually take, their transfer check-ins, and what happened.

When a traveller unlocks a splice, a trip is created with a private id. The
trip page lets them tap a button at each step of the self-transfer:

  landed            off the plane at the connection
  passport_done     through passport control (international arrivals)
  bags_done         bags collected (checked bag only)
  at_departures     at departures / the ticket-2 check-in desk
  through_security  through security for ticket 2

The gaps between taps are real self-transfer times, per airport, that no one
else collects. Once an airport has enough of them they replace CBP data and
estimates in the risk model (see ObservedTransfers and transfer.estimate).

Travellers who record at least three steps earn a credit. After the trip they
are asked whether they made it; that answer (or the flight-status checker's
inference) is the outcome that calibrates the risk grades.
"""
import json
import secrets
import statistics
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .store import LocalStore

STEPS = ("landed", "passport_done", "bags_done", "at_departures", "through_security")
STEP_LABELS = {
    "landed": "Off the plane",
    "passport_done": "Through passport control",
    "bags_done": "Bags collected",
    "at_departures": "At departures / check-in",
    "through_security": "Through security",
}
OUTCOMES = ("completed", "missed_connection", "ticket1_cancelled", "ticket2_cancelled", "entry_refused", "other")
CREDIT_MIN_STEPS = 3
MIN_OBSERVED = 5           # trips per airport before observed times are used
MAX_STEP_MINUTES = 240     # longer gaps are someone forgetting to tap, not a queue

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id                  TEXT PRIMARY KEY,
    created_at          REAL NOT NULL,
    search_id           TEXT,
    itinerary_id        TEXT NOT NULL,
    origin              TEXT NOT NULL,
    hub                 TEXT NOT NULL,
    destination         TEXT NOT NULL,
    legs_json           TEXT NOT NULL,
    leg1_arrives_utc    TEXT NOT NULL,
    leg2_departs_utc    TEXT NOT NULL,
    checked_bag         INTEGER NOT NULL,
    international       INTEGER NOT NULL,   -- ticket 1 arrives from another country: passport control
    nationality         TEXT,
    traveller_group     TEXT NOT NULL,      -- citizen | visitor, at the hub
    grade               TEXT,
    transfer_minutes    INTEGER,
    credit_cents        INTEGER NOT NULL DEFAULT 0,
    outcome             TEXT,
    outcome_source      TEXT,               -- traveller | flight_status
    outcome_detail      TEXT,
    outcome_at          REAL,
    leg1_actual_arrival TEXT,
    checked_status_at   REAL
);
CREATE INDEX IF NOT EXISTS trips_hub ON trips (hub);
CREATE TABLE IF NOT EXISTS trip_events (
    trip_id    TEXT NOT NULL,
    step       TEXT NOT NULL,
    ts         REAL NOT NULL,              -- when the traveller tapped (unix seconds, UTC)
    PRIMARY KEY (trip_id, step)
);
CREATE TABLE IF NOT EXISTS trip_alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id      TEXT NOT NULL,
    ts           REAL NOT NULL,
    severity     TEXT NOT NULL,              -- broken | tight | changed
    kind         TEXT NOT NULL,              -- schedule_change | ticket1_cancelled | ticket2_cancelled
    fingerprint  TEXT NOT NULL,              -- the situation; never alerted twice
    message      TEXT NOT NULL,
    options_json TEXT NOT NULL,
    UNIQUE (trip_id, fingerprint)
);
"""
# Columns added after the first release; added to existing databases on start.
_ADDED_COLUMNS = (("email", "TEXT"), ("stop_rating", "INTEGER"))


class TripError(Exception):
    pass


def _iso(dt: datetime) -> str:
    return dt.isoformat()


class TripLog:
    def __init__(self, store: LocalStore, credit_cents: int = 500):
        self.store = store
        self.credit_cents = credit_cents
        with store._lock:
            store._conn.executescript(_SCHEMA)
            have = {c[1] for c in store._conn.execute("PRAGMA table_info(trips)")}
            for col, kind in _ADDED_COLUMNS:
                if col not in have:
                    store._conn.execute(f"ALTER TABLE trips ADD COLUMN {col} {kind}")

    # ------------------------------------------------------------- create / read

    def create(self, legs, search_id: Optional[str], itinerary_id: str, checked_bag: bool,
               nationality: Optional[str], hub_country: Optional[str], international: bool = True,
               email: Optional[str] = None) -> str:
        """A trip for an unlocked splice. Grade and transfer time come from the prediction shown."""
        tid = secrets.token_urlsafe(9)
        l1, l2 = legs[0], legs[-1]
        group = "citizen" if nationality and hub_country and nationality.upper() == hub_country else "visitor"
        pred = self.store.execute(
            "SELECT grade, transfer_minutes FROM predictions WHERE itinerary_id=? ORDER BY ts DESC LIMIT 1",
            (itinerary_id,))
        grade, transfer_minutes = pred[0] if pred else (None, None)
        legs_json = json.dumps([{
            "id": l.id, "origin": l.origin, "destination": l.destination, "flight_number": l.flight_number,
            "carrier_code": l.carrier_code, "carrier_name": l.carrier_name,
            "departs_at": _iso(l.departs_at), "arrives_at": _iso(l.arrives_at),
            "departs_local": l.departs_local, "arrives_local": l.arrives_local,
        } for l in legs])
        self.store.execute(
            "INSERT INTO trips (id, created_at, search_id, itinerary_id, origin, hub, destination, legs_json, "
            "leg1_arrives_utc, leg2_departs_utc, checked_bag, international, nationality, traveller_group, grade, "
            "transfer_minutes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, time.time(), search_id, itinerary_id, l1.origin, l1.destination, l2.destination, legs_json,
             _iso(l1.arrives_at), _iso(l2.departs_at), 1 if checked_bag else 0, 1 if international else 0,
             (nationality or "").upper() or None, group, grade, transfer_minutes))
        if email:
            self.store.execute("UPDATE trips SET email=? WHERE id=?", (email.strip().lower(), tid))
        return tid

    def _row(self, trip_id: str) -> dict:
        cols = [c[1] for c in self.store.execute("PRAGMA table_info(trips)")]
        rows = self.store.execute("SELECT * FROM trips WHERE id=?", (trip_id,))
        if not rows:
            raise TripError("Trip not found")
        return dict(zip(cols, rows[0]))

    def get(self, trip_id: str) -> dict:
        t = self._row(trip_id)
        events = dict(self.store.execute("SELECT step, ts FROM trip_events WHERE trip_id=?", (trip_id,)))
        steps = [s for s in STEPS if s != "passport_done" or t["international"]]
        steps = [s for s in steps if s != "bags_done" or t["checked_bag"]]
        return {
            "id": t["id"], "origin": t["origin"], "hub": t["hub"], "destination": t["destination"],
            "legs": json.loads(t["legs_json"]), "checked_bag": bool(t["checked_bag"]), "grade": t["grade"],
            "transfer_minutes": t["transfer_minutes"],
            "steps": [{"step": s, "label": STEP_LABELS[s], "at": events.get(s)} for s in steps],
            "credit": t["credit_cents"] / 100, "credit_available": self.credit_cents / 100,
            "credit_needs_steps": CREDIT_MIN_STEPS,
            "outcome": t["outcome"], "outcome_source": t["outcome_source"],
            "ask_outcome": t["outcome_source"] != "traveller"
                           and time.time() > datetime.fromisoformat(t["leg2_departs_utc"]).timestamp(),
            "nationality": t["nationality"], "international": bool(t["international"]),
            "has_email": bool(t.get("email")), "stop_rating": t.get("stop_rating"),
            "alerts": self.alerts(trip_id),
        }

    # ------------------------------------------------------------- check-ins

    def record_step(self, trip_id: str, step: str, ts: Optional[float] = None) -> dict:
        if step not in STEPS:
            raise TripError(f"Unknown step {step}")
        t = self._row(trip_id)
        now = ts or time.time()
        arrival = datetime.fromisoformat(t["leg1_arrives_utc"]).timestamp()
        departure = datetime.fromisoformat(t["leg2_departs_utc"]).timestamp()
        # Taps are only accepted around the actual connection: from 6 h before the scheduled
        # landing (early arrivals, clock skew) to 6 h after ticket 2 leaves.
        if not arrival - 6 * 3600 <= now <= departure + 6 * 3600:
            raise TripError("Check-ins open when your first flight lands")
        events = dict(self.store.execute("SELECT step, ts FROM trip_events WHERE trip_id=?", (trip_id,)))
        later = [s for s in STEPS[STEPS.index(step) + 1:] if s in events]
        if later and now > min(events[s] for s in later):
            raise TripError("Steps must be recorded in order")
        self.store.execute("INSERT OR REPLACE INTO trip_events VALUES (?,?,?)", (trip_id, step, now))
        if t["credit_cents"] == 0 and len(set(events) | {step}) >= CREDIT_MIN_STEPS:
            self.store.execute("UPDATE trips SET credit_cents=? WHERE id=?", (self.credit_cents, trip_id))
        return self.get(trip_id)

    # ------------------------------------------------------------- outcomes

    def report_outcome(self, trip_id: str, outcome: str, detail: Optional[str] = None,
                       source: str = "traveller", predictions=None) -> dict:
        if outcome not in OUTCOMES:
            raise TripError(f"Unknown outcome {outcome}")
        t = self._row(trip_id)
        if source != "traveller" and t["outcome_source"] == "traveller":
            return self.get(trip_id)        # the traveller's own answer wins
        self.store.execute(
            "UPDATE trips SET outcome=?, outcome_source=?, outcome_detail=?, outcome_at=? WHERE id=?",
            (outcome, source, (detail or "")[:500] or None, time.time(), trip_id))
        if predictions is not None:
            predictions.record_outcome(t["itinerary_id"], outcome, f"{source}: {detail or ''}".strip(": "))
        return self.get(trip_id)

    def rate_stop(self, trip_id: str, rating: int) -> dict:
        """How the stop felt, 1 (awful) to 5 (easy): the ground truth for the convenience score."""
        if not 1 <= rating <= 5:
            raise TripError("Rating must be 1 to 5")
        self._row(trip_id)
        self.store.execute("UPDATE trips SET stop_rating=? WHERE id=?", (rating, trip_id))
        return self.get(trip_id)

    def set_email(self, trip_id: str, email: str) -> dict:
        self._row(trip_id)
        self.store.execute("UPDATE trips SET email=? WHERE id=?", (email.strip().lower(), trip_id))
        return self.get(trip_id)

    # ------------------------------------------------------------- flight-change alerts

    def all_rows(self) -> List[dict]:
        cols = [c[1] for c in self.store.execute("PRAGMA table_info(trips)")]
        return [dict(zip(cols, r)) for r in self.store.execute("SELECT * FROM trips")]

    def has_alert(self, trip_id: str, fingerprint: str) -> bool:
        return bool(self.store.execute("SELECT 1 FROM trip_alerts WHERE trip_id=? AND fingerprint=?",
                                       (trip_id, fingerprint)))

    def add_alert(self, trip_id: str, severity: str, kind: str, fingerprint: str, message: str,
                  options: List[str]) -> None:
        self.store.execute(
            "INSERT OR IGNORE INTO trip_alerts (trip_id, ts, severity, kind, fingerprint, message, options_json) "
            "VALUES (?,?,?,?,?,?,?)", (trip_id, time.time(), severity, kind, fingerprint, message,
                                       json.dumps(options)))

    def alerts(self, trip_id: str) -> List[dict]:
        rows = self.store.execute("SELECT ts, severity, kind, message, options_json FROM trip_alerts "
                                  "WHERE trip_id=? ORDER BY id DESC", (trip_id,))
        return [{"at": r[0], "severity": r[1], "kind": r[2], "message": r[3], "options": json.loads(r[4])}
                for r in rows]

    # ------------------------------------------------------------- stopover kit inputs

    def verified_stops(self, hub: str, nationality: Optional[str]) -> dict:
        """How many Splicer travellers with this passport got through this stop, and how many were refused."""
        if not nationality:
            return {"completed": 0, "entry_refused": 0}
        rows = self.store.execute(
            "SELECT outcome, COUNT(*) FROM trips WHERE hub=? AND nationality=? AND outcome IS NOT NULL "
            "GROUP BY outcome", (hub.upper(), nationality.upper()))
        d = dict(rows)
        return {"completed": d.get("completed", 0), "entry_refused": d.get("entry_refused", 0)}

    def awaiting_outcome(self, now: Optional[float] = None, settle_hours: float = 3) -> List[dict]:
        """Trips whose ticket 2 left at least `settle_hours` ago with no traveller answer."""
        now = now or time.time()
        cols = [c[1] for c in self.store.execute("PRAGMA table_info(trips)")]
        rows = self.store.execute(
            "SELECT * FROM trips WHERE (outcome_source IS NULL OR outcome_source != 'traveller')")
        out = []
        for r in rows:
            t = dict(zip(cols, r))
            if datetime.fromisoformat(t["leg2_departs_utc"]).timestamp() <= now - settle_hours * 3600 \
                    and t["outcome"] is None:
                out.append(t)
        return out

    def note_actual_arrival(self, trip_id: str, actual_utc: Optional[datetime]) -> None:
        self.store.execute("UPDATE trips SET leg1_actual_arrival=?, checked_status_at=? WHERE id=?",
                           (_iso(actual_utc) if actual_utc else None, time.time(), trip_id))

    # ------------------------------------------------------------- stats

    def summary(self) -> dict:
        n, with_steps, outcomes = self.store.execute(
            "SELECT COUNT(*), (SELECT COUNT(DISTINCT trip_id) FROM trip_events), "
            "SUM(CASE WHEN outcome IS NOT NULL THEN 1 ELSE 0 END) FROM trips")[0]
        return {"trips": n, "trips_with_check_ins": with_steps, "trips_with_outcome": outcomes or 0}


# ------------------------------------------------------------------ observed transfer times

@dataclass(frozen=True)
class Observed:
    typical: int
    slow: int
    n: int


def _p(vals: List[float], q: float) -> float:
    vals = sorted(vals)
    k = (len(vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


class ObservedTransfers:
    """Median and 90th-percentile step times at each airport, from travellers' check-ins.

    Steps (minutes between taps):
      passport  landed -> passport_done          (by citizen / visitor)
      bags      passport_done (or landed) -> bags_done
      walk      bags_done / passport_done / landed -> at_departures
      security  at_departures -> through_security
    """

    def __init__(self, store: LocalStore, min_trips: int = MIN_OBSERVED, ttl_seconds: int = 600):
        self.store = store
        self.min_trips = min_trips
        self.ttl = ttl_seconds
        self._cache: Tuple[float, Dict[tuple, Observed]] = (0.0, {})

    def _build(self) -> Dict[tuple, Observed]:
        rows = self.store.execute(
            "SELECT t.id, t.hub, t.traveller_group, e.step, e.ts FROM trips t "
            "JOIN trip_events e ON e.trip_id = t.id")
        by_trip: Dict[str, dict] = {}
        for tid, hub, group, step, ts in rows:
            d = by_trip.setdefault(tid, {"hub": hub, "group": group})
            d[step] = ts
        samples: Dict[tuple, List[float]] = {}

        def add(key, a, b):
            if a is None or b is None:
                return
            m = (b - a) / 60
            if 0 < m <= MAX_STEP_MINUTES:
                samples.setdefault(key, []).append(m)

        for d in by_trip.values():
            hub = d["hub"]
            add((hub, "passport", d["group"]), d.get("landed"), d.get("passport_done"))
            add((hub, "bags", "*"), d.get("passport_done", d.get("landed")), d.get("bags_done"))
            add((hub, "walk", "*"), d.get("bags_done", d.get("passport_done", d.get("landed"))), d.get("at_departures"))
            add((hub, "security", "*"), d.get("at_departures"), d.get("through_security"))
        return {k: Observed(round(statistics.median(v)), round(_p(v, 0.9)), len(v))
                for k, v in samples.items() if len(v) >= self.min_trips}

    def get(self, hub: str, step: str, group: str = "*") -> Optional[Observed]:
        built_at, table = self._cache
        if time.time() - built_at > self.ttl:
            table = self._build()
            self._cache = (time.time(), table)
        return table.get((hub, step, group))

    def invalidate(self) -> None:
        self._cache = (0.0, {})
