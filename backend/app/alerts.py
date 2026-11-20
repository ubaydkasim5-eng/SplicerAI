"""Price alerts and fare history.

A traveller "watches" a route and date. A scheduled job (scripts/run_alerts.py)
re-searches watched routes with a lean, budget-capped search and emails them
when a splice beats the regular fare by their threshold.

Every check (and every live search on the site) is also written to
`fare_history`: route, date, how far ahead, regular fare, best splice. Over
time that answers a question nobody else tracks: on which routes, and how far
ahead, do splices show up, and how big are the savings?

Notify rule: saving (after Splicer's fee) >= the watch's threshold, from a
splice graded A-C, and either never alerted before or at least $20 / 10% better
than the last alert. If the saving drops below the threshold, the watch re-arms.
"""
import secrets
import statistics
import time
from datetime import date, timedelta
from typing import Dict, List, Optional

from .models import Itinerary, SearchRequest, SearchResponse
from .store import LocalStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id                   TEXT PRIMARY KEY,
    created_at           REAL NOT NULL,
    email                TEXT NOT NULL,
    origin               TEXT NOT NULL,
    destination          TEXT NOT NULL,
    depart_on            TEXT NOT NULL,
    passengers           INTEGER NOT NULL DEFAULT 1,
    checked_bag          INTEGER NOT NULL DEFAULT 0,
    nationality          TEXT,
    min_saving           REAL NOT NULL,          -- in the search currency (USD market)
    active               INTEGER NOT NULL DEFAULT 1,
    last_checked_at      REAL,
    last_saving          REAL,
    last_notified_saving REAL,
    checks               INTEGER NOT NULL DEFAULT 0,
    alerts_sent          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS watches_email ON watches (email);
CREATE TABLE IF NOT EXISTS fare_history (
    ts           REAL NOT NULL,
    source       TEXT NOT NULL,      -- alert | search
    origin       TEXT NOT NULL,
    destination  TEXT NOT NULL,
    depart_on    TEXT NOT NULL,
    days_ahead   INTEGER NOT NULL,
    currency     TEXT NOT NULL,
    regular      REAL,
    best_splice  REAL,
    saving       REAL,
    saving_pct   REAL,
    hub          TEXT,
    stop_nights  INTEGER,
    grade        TEXT,
    convenience  INTEGER
);
CREATE INDEX IF NOT EXISTS fare_history_route ON fare_history (origin, destination);
"""

ALERTABLE_GRADES = {"A", "B", "C", None}
BUCKETS = ((0, 14, "0-2 weeks"), (15, 30, "2-4 weeks"), (31, 60, "1-2 months"),
           (61, 90, "2-3 months"), (91, 400, "3+ months"))


class AlertError(Exception):
    pass


def saving_of(it: Itinerary) -> float:
    return it.savings_after_fee if it.service_fee else it.net_savings


def best_splice(resp: SearchResponse) -> Optional[Itinerary]:
    ok = [i for i in resp.outbound.itineraries if (i.risk.grade in ALERTABLE_GRADES) and saving_of(i) > 0]
    return max(ok, key=saving_of, default=None)


class FareHistory:
    def __init__(self, store: LocalStore):
        self.store = store
        with store._lock:
            store._conn.executescript(_SCHEMA)

    def record(self, resp: SearchResponse, source: str, today: Optional[date] = None) -> None:
        out = resp.outbound
        if out.baseline is None:
            return
        today = today or date.today()
        b = best_splice(resp)
        regular = out.baseline.price_cents / 100
        self.store.execute(
            "INSERT INTO fare_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), source, out.origin.iata, out.destination.iata, out.date.isoformat(),
             (out.date - today).days, out.baseline.currency, regular,
             b.spliced_price if b else None, saving_of(b) if b else None, b.savings_pct if b else None,
             b.waypoint.iata if b else None, b.stop_nights if b else None,
             b.risk.grade if b else None, b.convenience.score if b and b.convenience else None))

    def stats(self, origin: str, destination: str) -> dict:
        rows = self.store.execute(
            "SELECT days_ahead, saving, saving_pct, hub FROM fare_history WHERE origin=? AND destination=?",
            (origin.upper(), destination.upper()))
        buckets = []
        for lo, hi, label in BUCKETS:
            sel = [r for r in rows if lo <= r[0] <= hi]
            wins = [r for r in sel if r[1] and r[1] > 0]
            buckets.append({
                "days_ahead": label, "checks": len(sel),
                "splice_found_share": round(len(wins) / len(sel), 3) if sel else None,
                "median_saving_pct": round(statistics.median(r[2] for r in wins), 1) if wins else None,
            })
        hubs: Dict[str, int] = {}
        for r in rows:
            if r[3]:
                hubs[r[3]] = hubs.get(r[3], 0) + 1
        return {"origin": origin.upper(), "destination": destination.upper(), "checks": len(rows),
                "by_days_ahead": buckets,
                "top_hubs": [h for h, _ in sorted(hubs.items(), key=lambda x: -x[1])[:5]]}


class WatchList:
    def __init__(self, store: LocalStore, max_per_email: int = 5):
        self.store = store
        self.max_per_email = max_per_email
        with store._lock:
            store._conn.executescript(_SCHEMA)

    _COLS = ("id", "created_at", "email", "origin", "destination", "depart_on", "passengers", "checked_bag",
             "nationality", "min_saving", "active", "last_checked_at", "last_saving", "last_notified_saving",
             "checks", "alerts_sent")

    def add(self, email: str, origin: str, destination: str, depart_on: date, min_saving: float,
            passengers: int = 1, checked_bag: bool = False, nationality: Optional[str] = None,
            today: Optional[date] = None) -> dict:
        email = email.strip().lower()
        if depart_on < (today or date.today()):
            raise AlertError("That date has already passed")
        n = self.store.execute("SELECT COUNT(*) FROM watches WHERE email=? AND active=1", (email,))[0][0]
        if n >= self.max_per_email:
            raise AlertError(f"You can watch up to {self.max_per_email} routes at a time")
        wid = secrets.token_urlsafe(9)
        self.store.execute(
            "INSERT INTO watches (id, created_at, email, origin, destination, depart_on, passengers, checked_bag, "
            "nationality, min_saving) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (wid, time.time(), email, origin.upper(), destination.upper(), depart_on.isoformat(), passengers,
             1 if checked_bag else 0, (nationality or "").upper() or None, float(min_saving)))
        return self.get(wid)

    def get(self, wid: str) -> dict:
        rows = self.store.execute(f"SELECT {', '.join(self._COLS)} FROM watches WHERE id=?", (wid,))
        if not rows:
            raise AlertError("Alert not found")
        w = dict(zip(self._COLS, rows[0]))
        w["active"], w["checked_bag"] = bool(w["active"]), bool(w["checked_bag"])
        return w

    def stop(self, wid: str) -> dict:
        self.get(wid)
        self.store.execute("UPDATE watches SET active=0 WHERE id=?", (wid,))
        return self.get(wid)

    @staticmethod
    def interval_hours(depart_on: date, today: date) -> int:
        """Daily inside two months of departure; every three days further out."""
        return 24 if (depart_on - today).days <= 60 else 72

    def due(self, now: Optional[float] = None, today: Optional[date] = None) -> List[dict]:
        now, today = now or time.time(), today or date.today()
        self.store.execute("UPDATE watches SET active=0 WHERE active=1 AND depart_on < ?", (today.isoformat(),))
        rows = self.store.execute(f"SELECT {', '.join(self._COLS)} FROM watches WHERE active=1 "
                                  "ORDER BY COALESCE(last_checked_at, 0)")
        out = []
        for r in rows:
            w = dict(zip(self._COLS, r))
            gap = self.interval_hours(date.fromisoformat(w["depart_on"]), today) * 3600 - 600
            if w["last_checked_at"] is None or now - w["last_checked_at"] >= gap:
                out.append(w)
        return out

    def checked(self, wid: str, saving: Optional[float], notified: bool, min_saving: float) -> None:
        if notified:
            self.store.execute("UPDATE watches SET last_checked_at=?, last_saving=?, last_notified_saving=?, "
                               "checks=checks+1, alerts_sent=alerts_sent+1 WHERE id=?",
                               (time.time(), saving, saving, wid))
        elif saving is None or saving < min_saving:      # below the line: re-arm
            self.store.execute("UPDATE watches SET last_checked_at=?, last_saving=?, last_notified_saving=NULL, "
                               "checks=checks+1 WHERE id=?", (time.time(), saving, wid))
        else:
            self.store.execute("UPDATE watches SET last_checked_at=?, last_saving=?, checks=checks+1 WHERE id=?",
                               (time.time(), saving, wid))


def should_notify(saving: Optional[float], min_saving: float, last_notified: Optional[float]) -> bool:
    if saving is None or saving < min_saving:
        return False
    if last_notified is None:
        return True
    return saving >= last_notified + max(20.0, 0.10 * last_notified)


def alert_email(w: dict, it: Itinerary, regular: float, public_url: str) -> tuple:
    cur = it.currency
    saving = saving_of(it)
    l1, l2 = it.legs[0], it.legs[-1]
    link = (f"{public_url}/?origin={w['origin']}&destination={w['destination']}&departure_date={w['depart_on']}"
            f"&passengers={w['passengers']}" + ("&bag=1" if w["checked_bag"] else "")
            + (f"&nationality={w['nationality']}" if w["nationality"] else "") + "&stopover_mode=1")
    conv = f"\nHow easy: {it.convenience.label} ({it.convenience.score}/100)" if it.convenience else ""
    subject = f"{w['origin']} → {w['destination']}: save {cur} {saving:,.0f} by splitting in {it.waypoint.city}"
    body = (
        f"A split ticket for {w['origin']} → {w['destination']} on {w['depart_on']} now beats the regular fare.\n\n"
        f"Regular fare: {cur} {regular:,.2f}\n"
        f"Split via {it.waypoint.city} ({it.waypoint.iata}): {cur} {it.spliced_price:,.2f}\n"
        f"You save: {cur} {saving:,.2f} ({it.savings_pct:.0f}%)\n"
        f"Stop: {it.stop_label}, {it.layover_minutes // 60} h {it.layover_minutes % 60} min on the ground\n"
        f"Ticket 1: {l1.carrier_name} {l1.flight_number}, leaves {l1.departs_local[:16].replace('T', ' ')}\n"
        f"Ticket 2: {l2.carrier_name} {l2.flight_number}, leaves {l2.departs_local[:16].replace('T', ' ')}\n"
        f"Safety grade: {it.risk.grade or '-'}{conv}\n\n"
        f"Prices change fast. See it live: {link}\n\n"
        f"Stop this alert: {public_url}/alerts/{w['id']}\n"
    )
    return subject, body


class AlertRunner:
    """Checks due watches inside a paid-request budget. `engine` should use lean settings."""

    def __init__(self, engine, watches: WatchList, history: FareHistory, notifier, budget: int,
                 per_check: int, public_url: str):
        self.engine, self.watches, self.history, self.notifier = engine, watches, history, notifier
        self.budget, self.per_check, self.public_url = budget, per_check, public_url

    async def run(self, now: Optional[float] = None, today: Optional[date] = None) -> dict:
        counts = {"due": 0, "checked": 0, "alerts": 0, "requests": 0, "skipped_budget": 0, "errors": 0}
        due = self.watches.due(now, today)
        counts["due"] = len(due)
        for w in due:
            if counts["requests"] + self.per_check > self.budget:
                counts["skipped_budget"] += 1
                continue
            req = SearchRequest(origin=w["origin"], destination=w["destination"],
                                departure_date=date.fromisoformat(w["depart_on"]), passengers=w["passengers"],
                                checked_bag=bool(w["checked_bag"]), nationality=w["nationality"],
                                stopover_mode=True)
            try:
                resp = await self.engine.search(req)
            except Exception:
                counts["errors"] += 1
                continue
            counts["checked"] += 1
            counts["requests"] += resp.outbound.provider_requests
            try:
                self.history.record(resp, "alert", today)
            except Exception:
                pass
            it = best_splice(resp)
            saving = saving_of(it) if it else None
            notify = should_notify(saving, w["min_saving"], w["last_notified_saving"])
            if notify:
                subject, body = alert_email(w, it, resp.outbound.baseline.price_cents / 100, self.public_url)
                await self.notifier.send(w["email"], subject, body, "price_alert", w["id"])
                counts["alerts"] += 1
            self.watches.checked(w["id"], saving, notify, w["min_saving"])
        return counts
