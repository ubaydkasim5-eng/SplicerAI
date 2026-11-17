"""Seed fare memory for free from the Travelpayouts / Aviasales Data API.

    TRAVELPAYOUTS_TOKEN=... python -m scripts.seed_fare_memory --from IAH DFW LAX SFO --to BOM DEL BLR HYD BKK MNL
    TRAVELPAYOUTS_TOKEN=... python -m scripts.seed_fare_memory --from IAH --to BOM --month 2027-01

Aviasales caches prices its own users found in the last 2-7 days. For every
origin we pull the cheapest one-way fares to ANY destination, and for every
destination the cheapest fares from ANY origin. That fills both ends of Pass 1
("match both ends from fare memory") before Splicer has spent a single paid
search. Cached prices are only used to rank; Pass 2 always re-prices live.

Written against the documented /aviasales/v3/prices_for_dates endpoint; not yet
run against a live token.
"""
import argparse
import os
import sys
import time
from datetime import date, datetime

import httpx

from app.config import get_settings
from app.store import LocalStore

URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"


def fetch(client, token, month, origin=None, dest=None):
    params = {"departure_at": month, "one_way": "true", "sorting": "price", "limit": 1000,
              "currency": "usd", "token": token, "page": 1}
    if origin:
        params["origin"] = origin
    if dest:
        params["destination"] = dest
    r = client.get(URL, params=params)
    r.raise_for_status()
    return r.json().get("data") or []


def rows_from(items, now):
    out = []
    for it in items:
        o = it.get("origin_airport") or it.get("origin")
        d = it.get("destination_airport") or it.get("destination")
        when = it.get("departure_at")
        if not (o and d and when and it.get("price")):
            continue
        try:
            dep = datetime.fromisoformat(when.replace("Z", "+00:00")).date()
        except ValueError:
            continue
        cents = int(round(float(it["price"]) * 100))
        airline = it.get("airline") or ""
        out.append((o, d, dep.isoformat(), airline, f"{airline}{it.get('flight_number', '')}",
                    int(it.get("transfers") or 0), 1, cents, "USD", cents, "travelpayouts", now))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="origins", nargs="*", default=[])
    ap.add_argument("--to", dest="dests", nargs="*", default=[])
    ap.add_argument("--month", nargs="*", default=[date.today().strftime("%Y-%m")])
    a = ap.parse_args()
    token = os.environ.get("TRAVELPAYOUTS_TOKEN")
    if not token:
        sys.exit("Set TRAVELPAYOUTS_TOKEN (free with a Travelpayouts partner account)")
    store = LocalStore(get_settings().store_path)
    total = 0
    with httpx.Client(timeout=30) as client:
        for month in a.month:
            for kind, codes in (("origin", a.origins), ("dest", a.dests)):
                for code in codes:
                    try:
                        items = fetch(client, token, month, **{kind: code.upper()})
                    except Exception as e:
                        print(f"{kind}={code} {month}: failed ({e})")
                        continue
                    rows = rows_from(items, time.time())
                    if rows:
                        store.executemany("INSERT INTO fare_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                    total += len(rows)
                    print(f"{kind}={code} {month}: {len(rows)} fares")
                    time.sleep(0.3)
    print(f"seeded {total} fares into {get_settings().store_path}")


if __name__ == "__main__":
    main()
