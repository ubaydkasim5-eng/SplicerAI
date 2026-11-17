"""Load the route map (who flies where, how often) from the AirLabs Routes API.

    AIRLABS_API_KEY=... python -m scripts.load_routes_airlabs IAH DFW LAX SFO BOM DEL ...
    AIRLABS_API_KEY=... python -m scripts.load_routes_airlabs --large      # every large airport (~600 calls)

Each call fetches all scheduled departures from one airport and stores weekly
frequency per (origin, destination, airline) in the local store's route_edges.
Pass 1 then considers every airport with flights from the origin AND into the
destination, even ones Splicer has never priced.

Written against the documented v9 /routes endpoint; not yet run against a live
key. Aviation Edge's /v2/public/routes is a drop-in alternative (same shape idea).
"""
import csv
import os
import sys
import time
from collections import defaultdict

import httpx

from app.config import get_settings
from app.data.airports import WORLD_CSV
from app.store import LocalStore, RouteMap

URL = "https://airlabs.co/api/v9/routes"


def departures(client: httpx.Client, key: str, iata: str):
    r = client.get(URL, params={"dep_iata": iata, "api_key": key,
                                "_fields": "dep_iata,arr_iata,airline_iata,flight_iata,days"})
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise RuntimeError(f"{iata}: {body['error']}")
    return body.get("response") or []


def main(args):
    key = os.environ.get("AIRLABS_API_KEY")
    if not key:
        sys.exit("Set AIRLABS_API_KEY")
    if args == ["--large"]:
        with open(WORLD_CSV, newline="", encoding="utf-8") as f:
            args = [r["iata"] for r in csv.DictReader(f) if r["size"] == "large"]
    routes = RouteMap(LocalStore(get_settings().store_path))
    with httpx.Client(timeout=30) as client:
        for i, iata in enumerate(args, 1):
            try:
                rows = departures(client, key, iata.upper())
            except Exception as e:
                print(f"[{i}/{len(args)}] {iata}: failed ({e})")
                continue
            weekly = defaultdict(int)
            for r in rows:
                if r.get("arr_iata") and r.get("dep_iata"):
                    days = r.get("days") or []
                    weekly[(r["dep_iata"], r["arr_iata"], r.get("airline_iata") or "")] += len(days) or 1
            routes.upsert([(o, d, al, n, "airlabs") for (o, d, al), n in weekly.items()])
            print(f"[{i}/{len(args)}] {iata}: {len(weekly)} airline-routes")
            time.sleep(0.2)


if __name__ == "__main__":
    main(sys.argv[1:])
