"""Which transfer cities win, per route and month.

After every search, each transfer city that was priced is recorded as a win
(it produced at least one splice cheaper than the regular fare) or a loss.
The Pass 1 planner then:

  * tries past winners for the route first (same month, then any month), and
  * skips cities priced several times on the route that never won, but only
    for a while: losses older than `loser_window_days` expire, so a city that
    lost in February is tried again in May (fares and schedules change), and
  * reports when each city was last priced on the route, so exploration slots
    go to cities never tried or not tried for longest (see planner.py),

so the same handful of paid searches finds more savings over time. A
newcomer without this history has to search wider, which costs more.
"""
import time
from typing import Dict, Iterable, List, Set, Tuple

from .store import LocalStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS splice_stats (
    origin       TEXT NOT NULL,
    destination  TEXT NOT NULL,
    month        INTEGER NOT NULL,
    hub          TEXT NOT NULL,
    priced       INTEGER NOT NULL DEFAULT 0,
    wins         INTEGER NOT NULL DEFAULT 0,
    best_pct     REAL,
    last_ts      REAL NOT NULL,
    PRIMARY KEY (origin, destination, month, hub)
);
"""


class SpliceWins:
    def __init__(self, store: LocalStore, loser_after: int = 3, loser_window_days: float = 45):
        self.store = store
        self.loser_after = loser_after
        self.loser_window = loser_window_days * 86400
        with store._lock:
            store._conn.executescript(_SCHEMA)

    def record(self, origin: str, dest: str, month: int, priced: Iterable[str], winners: Dict[str, float]) -> None:
        now = time.time()
        rows = []
        for hub in set(priced) | set(winners):
            won = hub in winners
            pct = winners.get(hub)
            rows.append((origin, dest, month, hub, 1, 1 if won else 0, pct, now))
        if not rows:
            return
        self.store.executemany(
            "INSERT INTO splice_stats VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(origin, destination, month, hub) DO UPDATE SET "
            "priced = priced + excluded.priced, wins = wins + excluded.wins, "
            "best_pct = CASE WHEN excluded.best_pct IS NULL THEN best_pct "
            "WHEN best_pct IS NULL OR excluded.best_pct > best_pct THEN excluded.best_pct ELSE best_pct END, "
            "last_ts = excluded.last_ts", rows)

    def winners(self, origin: str, dest: str, month: int) -> List[Tuple[str, float, int, float]]:
        """(hub, win rate, wins, best saving %) best first: this month's record, then all months."""
        def q(where, params):
            return self.store.execute(
                "SELECT hub, SUM(wins), SUM(priced), MAX(best_pct) FROM splice_stats "
                f"WHERE origin=? AND destination=? {where} GROUP BY hub HAVING SUM(wins) > 0", params)
        month_rows = q("AND month=?", (origin, dest, month))
        any_rows = q("", (origin, dest))
        seen, out = set(), []
        for rows in (month_rows, any_rows):
            ranked = sorted(rows, key=lambda r: (-(r[1] / r[2]), -(r[3] or 0), r[0]))
            for hub, wins, priced, best in ranked:
                if hub not in seen:
                    seen.add(hub)
                    out.append((hub, round(wins / priced, 3), wins, best or 0.0))
        return out

    def losers(self, origin: str, dest: str, now: float = None) -> Set[str]:
        """Cities priced at least `loser_after` times on this route recently that never produced a splice.

        Only records touched in the last `loser_window_days` count, and a city that ever won is never a loser.
        """
        since = (now or time.time()) - self.loser_window
        rows = self.store.execute(
            "SELECT hub FROM splice_stats WHERE origin=? AND destination=? GROUP BY hub "
            "HAVING SUM(wins) = 0 AND SUM(CASE WHEN last_ts >= ? THEN priced ELSE 0 END) >= ?",
            (origin, dest, since, self.loser_after))
        return {r[0] for r in rows}

    def last_priced(self, origin: str, dest: str) -> Dict[str, float]:
        """When each city was last priced on this route (unix seconds)."""
        rows = self.store.execute(
            "SELECT hub, MAX(last_ts) FROM splice_stats WHERE origin=? AND destination=? GROUP BY hub",
            (origin, dest))
        return {h: ts for h, ts in rows}

    def size(self) -> int:
        return self.store.execute("SELECT COUNT(*) FROM splice_stats")[0][0]
