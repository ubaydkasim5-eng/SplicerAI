"""Week 1: measure the one number the thesis rests on.

How often does a spliced route beat the market fare, and by how much?

    # Dry run on the mock inventory (no keys, no cost):
    python -m scripts.proof_of_savings --dates 4

    # Real run (Duffel LIVE token; test-mode prices are fake):
    DUFFEL_API_TOKEN=duffel_live_... python -m scripts.proof_of_savings --dates 30 --every 3

Writes results/proof_<timestamp>.csv (one row per route+date) and prints a summary:
hit rate, median / p75 savings, best hubs, and paid searches used with the
estimated Duffel excess-search cost. Every price fetched also lands in fare
memory, so the run doubles as the first fare-memory seed.
"""
import argparse
import asyncio
import csv
import statistics
import time
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from app.config import get_settings
from app.main import build_services
from app.models import SearchRequest
from app.store import DUFFEL_EXCESS_FEE_USD, DUFFEL_FREE_RATIO

# Strategy corridors: Texas -> India, California -> East / Southeast Asia, plus the deck's examples.
DEFAULT_ROUTES = [
    ("IAH", "BOM"), ("IAH", "DEL"), ("DFW", "HYD"), ("DFW", "BLR"), ("DFW", "DEL"), ("AUS", "AMD"),
    ("LAX", "BKK"), ("SFO", "MNL"), ("LAX", "SGN"), ("SFO", "ICN"), ("LAX", "CEI"), ("DFW", "SIN"),
]
MOCK_ROUTES = [("IAH", "BOM"), ("IAH", "DEL"), ("DFW", "BLR"), ("LAX", "BKK"), ("SFO", "MNL"), ("DFW", "SIN")]


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


async def run(args):
    settings = get_settings()
    settings = replace(settings, service_fee_usd=0.0)   # measure raw savings; the fee is a pricing decision
    svc = build_services(settings)
    engine, flights = svc["engine"], svc["flights"]
    live = flights.name != "mock"
    routes = [tuple(r.upper().split("-")) for r in args.routes] if args.routes else (DEFAULT_ROUTES if live else MOCK_ROUTES)
    start = date.today() + timedelta(days=args.lead)
    dates = [start + timedelta(days=i * args.every) for i in range(args.dates)]

    out_dir = Path("results")
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"proof_{time.strftime('%Y%m%d_%H%M%S')}_{flights.name}.csv"
    rows, savings_pct, hubs, requests = [], [], Counter(), 0
    print(f"provider={flights.name}  routes={len(routes)}  dates={len(dates)}  -> {len(routes) * len(dates)} searches")
    try:
        for o, d in routes:
            for day in dates:
                try:
                    res = await engine.search(SearchRequest(origin=o, destination=d, departure_date=day))
                except Exception as e:
                    print(f"  {o}-{d} {day}: error {e}")
                    continue
                r = res.outbound
                requests += r.provider_requests
                best = r.itineraries[0] if r.itineraries else None
                row = {
                    "origin": o, "destination": d, "date": day.isoformat(),
                    "baseline": r.baseline.price if r.baseline else None,
                    "baseline_currency": r.baseline.currency if r.baseline else None,
                    "baseline_stops": r.baseline.stops if r.baseline else None,
                    "best_spliced": best.spliced_price if best else None,
                    "savings": best.net_savings if best else 0,
                    "savings_pct": best.savings_pct if best else 0,
                    "hub": best.waypoint.iata if best else None,
                    "stop": best.stop_label if best else None,
                    "best_same_day_pct": max((i.savings_pct for i in r.itineraries if i.stop_nights == 0), default=0),
                    "best_next_day_pct": max((i.savings_pct for i in r.itineraries if i.stop_nights == 1), default=0),
                    "best_2_3_day_pct": max((i.savings_pct for i in r.itineraries if i.stop_nights >= 2), default=0),
                    "layover_h": round(best.layover_minutes / 60, 1) if best else None,
                    "risk": best.risk.level.value if best else None,
                    "winning_splices": len(r.itineraries),
                    "hubs_shortlisted": len(r.waypoints_considered),
                    "hubs_priced": sum(w.priced for w in r.waypoints_considered),
                    "paid_requests": r.provider_requests,
                }
                rows.append(row)
                if r.baseline is not None:
                    savings_pct.append(row["savings_pct"])
                if best:
                    hubs[best.waypoint.iata] += 1
                print(f"  {o}-{d} {day}: base {row['baseline']} best {row['best_spliced']} "
                      f"({row['savings_pct']}% via {row['hub']}) req={r.provider_requests}")
    finally:
        await flights.aclose()

    if rows:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    wins = [p for p in savings_pct if p > 0]
    print("\n=== Proof of savings ===")
    print(f"searches with a baseline : {len(savings_pct)}")
    if savings_pct:
        print(f"splice beats market fare : {len(wins)}/{len(savings_pct)} = {100 * len(wins) / len(savings_pct):.0f}%")
    if wins:
        print(f"savings when it wins     : median {statistics.median(wins):.1f}%  p75 {pct(wins, 0.75):.1f}%  "
              f"max {max(wins):.1f}%")
        print(f"share of searches >=25%  : {100 * sum(p >= 25 for p in savings_pct) / len(savings_pct):.0f}%")
    for col, name in (("best_same_day_pct", "same day"), ("best_next_day_pct", "next day"), ("best_2_3_day_pct", "2-3 days")):
        vals = [r[col] for r in rows if r["baseline"] is not None]
        if vals:
            hits = [v for v in vals if v > 0]
            med = f"median {statistics.median(hits):.1f}%" if hits else "-"
            print(f"  {name:<9} beats fare : {100 * len(hits) / len(vals):.0f}% of searches, {med}")
    print(f"top winning hubs         : {', '.join(f'{h} x{n}' for h, n in hubs.most_common(8)) or '-'}")
    print(f"paid searches used       : {requests}  ({requests / max(1, len(rows)):.0f} per search)")
    if live:
        print(f"est. Duffel excess fees  : ${max(0, requests - DUFFEL_FREE_RATIO) * DUFFEL_EXCESS_FEE_USD:.2f} "
              f"(with zero bookings, first {DUFFEL_FREE_RATIO} free)")
    print(f"fare memory observations : {svc['fare_memory'].size()}")
    print(f"csv                      : {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--routes", nargs="*", help="e.g. IAH-BOM LAX-BKK (default: strategy corridors)")
    ap.add_argument("--dates", type=int, default=10, help="number of departure dates per route")
    ap.add_argument("--every", type=int, default=3, help="days between departure dates")
    ap.add_argument("--lead", type=int, default=21, help="days from today to the first departure")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()
