"""Messages to travellers: price alerts and flight-change warnings.

Every message is written to the `outbox` table first (so nothing is lost and
tests can read what would have been sent). If RESEND_API_KEY is set, it is
also emailed through Resend. Without a key, messages wait in the outbox.
The Resend adapter is not exercised by the test-suite.
"""
import time
from typing import List, Optional

import httpx

from .store import LocalStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    kind      TEXT NOT NULL,     -- price_alert | schedule_change
    ref       TEXT,              -- watch id / trip id
    to_addr   TEXT NOT NULL,
    subject   TEXT NOT NULL,
    body      TEXT NOT NULL,
    sent      INTEGER NOT NULL DEFAULT 0,
    error     TEXT
);
"""


class Notifier:
    def __init__(self, store: LocalStore, resend_api_key: Optional[str] = None,
                 sender: str = "Splicer <alerts@splicer.ai>"):
        self.store = store
        self.key = resend_api_key
        self.sender = sender
        with store._lock:
            store._conn.executescript(_SCHEMA)

    @property
    def name(self) -> str:
        return "resend" if self.key else "outbox only"

    async def send(self, to: str, subject: str, body: str, kind: str, ref: Optional[str] = None) -> bool:
        self.store.execute("INSERT INTO outbox (ts, kind, ref, to_addr, subject, body) VALUES (?,?,?,?,?,?)",
                           (time.time(), kind, ref, to, subject, body))
        row_id = self.store.execute("SELECT last_insert_rowid()")[0][0]
        if not self.key:
            return False
        try:
            async with httpx.AsyncClient(timeout=15.0) as c:
                r = await c.post("https://api.resend.com/emails",
                                 headers={"Authorization": f"Bearer {self.key}"},
                                 json={"from": self.sender, "to": [to], "subject": subject, "text": body})
            ok = r.status_code < 300
            self.store.execute("UPDATE outbox SET sent=?, error=? WHERE id=?",
                               (1 if ok else 0, None if ok else f"{r.status_code} {r.text[:200]}", row_id))
            return ok
        except httpx.HTTPError as e:
            self.store.execute("UPDATE outbox SET error=? WHERE id=?", (str(e)[:200], row_id))
            return False

    def messages(self, kind: Optional[str] = None, ref: Optional[str] = None) -> List[dict]:
        sql, args = "SELECT ts, kind, ref, to_addr, subject, body, sent FROM outbox WHERE 1=1", []
        if kind:
            sql, args = sql + " AND kind=?", args + [kind]
        if ref:
            sql, args = sql + " AND ref=?", args + [ref]
        rows = self.store.execute(sql + " ORDER BY id", args)
        return [dict(zip(("ts", "kind", "ref", "to", "subject", "body", "sent"), r)) for r in rows]
