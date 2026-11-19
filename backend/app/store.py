"""Persistent local store (SQLite): fare memory, route map and unit-economics telemetry.

One file, three concerns:

  * FareMemory   - every price Splicer ever fetches, normalised to USD cents.
                   Pass 1 ranks split points from it for free; it is the moat.
  * RouteMap     - who flies where (loaded from a routes API, plus every nonstop
                   leg Splicer has seen priced). Implements RouteGraph.
  * Telemetry    - searches, paid provider requests, unlocks and bookings, so the
                   one number that decides viability (searches per booking) is
                   visible from day one.

SQLite keeps setup at zero. The schema is plain SQL, so moving it to Postgres
later is a connection-string change plus `db/schema.sql`.
"""
import sqlite3
import threading
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .models import FlightOffer
from .waypoints import RouteGraph

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fare_observations (
    origin          TEXT NOT NULL,
    destination     TEXT NOT NULL,
    depart_date     TEXT NOT NULL,          -- local departure date, ISO
    carrier_code    TEXT,
    flight_number   TEXT,
    stops           INTEGER NOT NULL,
    passengers      INTEGER NOT NULL,
    price_cents     INTEGER NOT NULL,       -- total, in `currency`
    currency        TEXT NOT NULL,
    usd_cents_pp    INTEGER,                -- per passenger, USD (NULL if no FX rate)
    source          TEXT NOT NULL,
    observed_at     REAL NOT NULL           -- unix seconds
);
CREATE INDEX IF NOT EXISTS fo_od ON fare_observations (origin, destination, depart_date);
CREATE INDEX IF NOT EXISTS fo_dest ON fare_observations (destination, origin);

CREATE TABLE IF NOT EXISTS route_edges (
    origin           TEXT NOT NULL,
    destination      TEXT NOT NULL,
    carrier_code     TEXT NOT NULL DEFAULT '',
    weekly_frequency INTEGER NOT NULL,
    source           TEXT NOT NULL,
    updated_at       REAL NOT NULL,
    PRIMARY KEY (origin, destination, carrier_code, source)
);
CREATE INDEX IF NOT EXISTS re_dest ON route_edges (destination, origin);

CREATE TABLE IF NOT EXISTS search_events (
    id                TEXT PRIMARY KEY,
    ts                REAL NOT NULL,
    origin            TEXT NOT NULL,
    destination       TEXT NOT NULL,
    depart_date       TEXT NOT NULL,
    provider          TEXT NOT NULL,
    provider_requests INTEGER NOT NULL,
    hubs_priced       INTEGER NOT NULL,
    itineraries       INTEGER NOT NULL,
    best_savings_pct  REAL
);
CREATE TABLE IF NOT EXISTS predictions (
    search_id          TEXT NOT NULL,
    itinerary_id       TEXT NOT NULL,
    ts                 REAL NOT NULL,
    model_version      TEXT NOT NULL,
    origin             TEXT NOT NULL,
    hub                TEXT NOT NULL,
    destination        TEXT NOT NULL,
    leg1_flight        TEXT NOT NULL,
    leg1_departs_utc   TEXT NOT NULL,
    leg1_arrives_utc   TEXT NOT NULL,
    leg2_flight        TEXT NOT NULL,
    leg2_departs_utc   TEXT NOT NULL,
    layover_minutes    INTEGER NOT NULL,
    stop_nights        INTEGER NOT NULL,
    checked_bag        INTEGER NOT NULL,
    nationality        TEXT,
    grade              TEXT,
    completion_chance  REAL,
    transfer_minutes   INTEGER,
    recovery_options   INTEGER,
    weather_note       TEXT,
    factors_json       TEXT,
    unlocked_at        REAL,                -- traveller unlocked / booked this splice
    outcome            TEXT,                -- completed | missed_connection | cancelled | other (filled later)
    outcome_detail     TEXT,
    outcome_at         REAL,
    PRIMARY KEY (search_id, itinerary_id)
);
CREATE INDEX IF NOT EXISTS pr_itin ON predictions (itinerary_id);

CREATE TABLE IF NOT EXISTS funnel_events (
    ts         REAL NOT NULL,
    kind       TEXT NOT NULL,     -- unlock | booking | link_click
    ref        TEXT,
    amount_usd REAL
);
"""


class LocalStore:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)

    def execute(self, sql: str, params: Iterable = ()) -> List[tuple]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def executemany(self, sql: str, rows: List[tuple]) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            self._conn.executemany(sql, rows)
            self._conn.execute("COMMIT")


# ---------------------------------------------------------------- fare memory

class FareMemory:
    def __init__(self, store: LocalStore, fx, max_age_days: int = 21):
        self.store = store
        self.fx = fx
        self.max_age_days = max_age_days

    def record(self, offers: List[FlightOffer], on: date, passengers: int) -> None:
        if not offers:
            return
        now = time.time()
        rows = []
        for o in offers:
            usd = self.fx.to_usd_cents(o.price_cents, o.currency)
            rows.append(
                (
                    o.origin, o.destination, on.isoformat(), o.carrier_code, o.flight_number, o.stops,
                    passengers, o.price_cents, o.currency,
                    None if usd is None else usd // max(1, passengers), o.source, now,
                )
            )
        self.store.executemany(
            "INSERT INTO fare_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows
        )

    def _since(self) -> float:
        return time.time() - self.max_age_days * 86400

    @staticmethod
    def _window(on: date, days: int) -> Tuple[str, str]:
        return (on - timedelta(days=days)).isoformat(), (on + timedelta(days=days)).isoformat()

    def cheapest_usd_pp(self, origin: str, dest: str, on: date, window_days: int = 3) -> Optional[int]:
        lo, hi = self._window(on, window_days)
        r = self.store.execute(
            "SELECT MIN(usd_cents_pp) FROM fare_observations WHERE origin=? AND destination=? "
            "AND depart_date BETWEEN ? AND ? AND observed_at>=? AND usd_cents_pp IS NOT NULL",
            (origin, dest, lo, hi, self._since()),
        )
        return r[0][0] if r and r[0][0] is not None else None

    def from_origin(self, origin: str, on: date, window_days: int = 3) -> Dict[str, int]:
        lo, hi = self._window(on, window_days)
        return dict(self.store.execute(
            "SELECT destination, MIN(usd_cents_pp) FROM fare_observations WHERE origin=? "
            "AND depart_date BETWEEN ? AND ? AND observed_at>=? AND usd_cents_pp IS NOT NULL GROUP BY 1",
            (origin, lo, hi, self._since()),
        ))

    def into_dest(self, dest: str, on: date, window_days: int = 5) -> Dict[str, int]:
        lo, hi = self._window(on, window_days)
        return dict(self.store.execute(
            "SELECT origin, MIN(usd_cents_pp) FROM fare_observations WHERE destination=? "
            "AND depart_date BETWEEN ? AND ? AND observed_at>=? AND usd_cents_pp IS NOT NULL GROUP BY 1",
            (dest, lo, hi, self._since()),
        ))

    def size(self) -> int:
        return self.store.execute("SELECT COUNT(*) FROM fare_observations")[0][0]


# ---------------------------------------------------------------- route map

class RouteMap(RouteGraph):
    """Route edges from a routes API plus nonstop legs seen in fare memory.

    An airport with no outgoing edges at all is "unknown" (None), not "no routes",
    so a thin map never silently prunes candidates.
    """

    source = "route map"

    def __init__(self, store: LocalStore):
        self.store = store
        self._cache: Optional[Tuple[float, Dict[Tuple[str, str], int], set]] = None

    def _load(self) -> Tuple[Dict[Tuple[str, str], int], set]:
        if self._cache and self._cache[0] > time.monotonic():
            return self._cache[1], self._cache[2]
        edges: Dict[Tuple[str, str], int] = {}
        for o, d, f in self.store.execute(
            "SELECT origin, destination, SUM(weekly_frequency) FROM route_edges GROUP BY 1, 2"
        ):
            edges[(o, d)] = int(f)
        for o, d in self.store.execute(
            "SELECT DISTINCT origin, destination FROM fare_observations WHERE stops=0"
        ):
            edges.setdefault((o, d), 7)  # seen flying: at least ~daily is a fair prior
        known = {o for o, _ in edges}
        self._cache = (time.monotonic() + 300, edges, known)
        return edges, known

    def invalidate(self) -> None:
        self._cache = None

    def weekly_frequency(self, a, b) -> Optional[int]:
        edges, known = self._load()
        if a.iata not in known:
            return None
        return edges.get((a.iata, b.iata), 0)

    def destinations_from(self, iata: str) -> List[str]:
        edges, _ = self._load()
        return [d for (o, d) in edges if o == iata]

    def origins_into(self, iata: str) -> List[str]:
        edges, _ = self._load()
        return [o for (o, d) in edges if d == iata]

    def upsert(self, rows: List[Tuple[str, str, str, int, str]]) -> None:
        now = time.time()
        self.store.executemany(
            "INSERT OR REPLACE INTO route_edges VALUES (?,?,?,?,?,?)", [r + (now,) for r in rows]
        )
        self.invalidate()


# ---------------------------------------------------------------- telemetry

DUFFEL_FREE_RATIO = 1500
DUFFEL_EXCESS_FEE_USD = 0.005


class Telemetry:
    def __init__(self, store: LocalStore):
        self.store = store

    def search(self, origin, dest, on: date, provider: str, requests: int, hubs: int,
               itineraries: int, best_pct: Optional[float]) -> str:
        sid = uuid.uuid4().hex[:16]
        self.store.execute(
            "INSERT INTO search_events VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, time.time(), origin, dest, on.isoformat(), provider, requests, hubs, itineraries, best_pct),
        )
        return sid

    def funnel(self, kind: str, ref: Optional[str] = None, amount_usd: Optional[float] = None) -> None:
        self.store.execute("INSERT INTO funnel_events VALUES (?,?,?,?)", (time.time(), kind, ref, amount_usd))

    def summary(self, days: int = 30) -> dict:
        since = time.time() - days * 86400
        s = self.store.execute(
            "SELECT COUNT(*), COALESCE(SUM(provider_requests),0), "
            "SUM(CASE WHEN itineraries>0 THEN 1 ELSE 0 END), AVG(best_savings_pct) "
            "FROM search_events WHERE ts>=?", (since,),
        )[0]
        f = dict(self.store.execute(
            "SELECT kind, COUNT(*) FROM funnel_events WHERE ts>=? GROUP BY 1", (since,)
        ))
        revenue = self.store.execute(
            "SELECT COALESCE(SUM(amount_usd),0) FROM funnel_events WHERE ts>=? AND kind IN ('unlock','booking')",
            (since,),
        )[0][0]
        searches, requests, with_splice, avg_best = s
        conversions = f.get("unlock", 0) + f.get("booking", 0)
        bookings = f.get("booking", 0)
        excess = max(0, requests - DUFFEL_FREE_RATIO * max(1, bookings))
        return {
            "window_days": days,
            "searches": searches,
            "searches_with_a_winning_splice": with_splice or 0,
            "hit_rate": round((with_splice or 0) / searches, 3) if searches else None,
            "avg_best_savings_pct": round(avg_best, 1) if avg_best is not None else None,
            "provider_requests": requests,
            "provider_requests_per_search": round(requests / searches, 1) if searches else None,
            "unlocks": f.get("unlock", 0),
            "bookings": bookings,
            "link_clicks": f.get("link_click", 0),
            "searches_per_conversion": round(searches / conversions, 1) if conversions else None,
            "revenue_usd": round(revenue, 2),
            "duffel_excess_search_fees_usd_est": round(excess * DUFFEL_EXCESS_FEE_USD, 2),
        }


# ---------------------------------------------------------------- prediction log

RISK_MODEL_VERSION = "chain-v1"


class PredictionLog:
    """Every risk prediction shown, with its inputs, and blank outcome fields.

    Comparing what was predicted with what actually happened (filled in later by the
    outcome checker) is how the risk scores get calibrated, and over time it is data
    nobody else has.
    """

    def __init__(self, store: LocalStore):
        self.store = store

    def log_shown(self, search_id: Optional[str], req, itineraries) -> int:
        import json
        sid = search_id or uuid.uuid4().hex[:16]
        rows = []
        now = time.time()
        for it in itineraries:
            l1, l2 = it.legs[0], it.legs[-1]
            r = it.risk
            rows.append((
                sid, it.id, now, RISK_MODEL_VERSION, l1.origin, it.waypoint.iata, l2.destination,
                l1.flight_number, l1.departs_at.isoformat(), l1.arrives_at.isoformat(),
                l2.flight_number, l2.departs_at.isoformat(), it.layover_minutes, it.stop_nights,
                1 if req.checked_bag else 0, req.nationality, r.grade, r.completion_chance, r.transfer_minutes,
                r.recovery_options, r.weather, json.dumps(r.factors, sort_keys=True),
            ))
        if rows:
            self.store.executemany(
                "INSERT OR IGNORE INTO predictions (search_id, itinerary_id, ts, model_version, origin, hub, "
                "destination, leg1_flight, leg1_departs_utc, leg1_arrives_utc, leg2_flight, leg2_departs_utc, "
                "layover_minutes, stop_nights, checked_bag, nationality, grade, completion_chance, transfer_minutes, "
                "recovery_options, weather_note, factors_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
        return len(rows)

    def mark_unlocked(self, itinerary_id: str, search_id: Optional[str] = None) -> int:
        if search_id:
            sql, params = ("UPDATE predictions SET unlocked_at=? WHERE itinerary_id=? AND search_id=? "
                           "AND unlocked_at IS NULL", (time.time(), itinerary_id, search_id))
        else:
            sql, params = ("UPDATE predictions SET unlocked_at=? WHERE itinerary_id=? AND unlocked_at IS NULL",
                           (time.time(), itinerary_id))
        with self.store._lock:
            cur = self.store._conn.execute(sql, params)
            return cur.rowcount

    def record_outcome(self, itinerary_id: str, outcome: str, detail: Optional[str] = None) -> int:
        """For the outcome checker (next round): what actually happened to an unlocked trip."""
        with self.store._lock:
            cur = self.store._conn.execute(
                "UPDATE predictions SET outcome=?, outcome_detail=?, outcome_at=? "
                "WHERE itinerary_id=? AND unlocked_at IS NOT NULL",
                (outcome, detail, time.time(), itinerary_id))
            return cur.rowcount

    def calibration(self) -> List[dict]:
        """Predicted vs actual by grade, for trips with a recorded outcome."""
        rows = self.store.execute(
            "SELECT grade, COUNT(*), AVG(completion_chance), "
            "AVG(CASE WHEN outcome='completed' THEN 1.0 ELSE 0.0 END) "
            "FROM predictions WHERE outcome IS NOT NULL GROUP BY grade ORDER BY grade")
        return [{"grade": g, "trips": n, "predicted": round(p or 0, 3), "actual": round(a or 0, 3)}
                for g, n, p, a in rows]
