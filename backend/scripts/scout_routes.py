"""Scout: hunt for NEW splices on the routes people care about.

Normal searches lean on memory (past winners, remembered prices) to stay cheap.
That's efficient but can be slow to notice a city that has just become cheap.
The scout spends a small, fixed budget off-peak searching ONLY exploration
cities on busy routes: cities never tried on that route first, then the ones
tried longest ago. Whatever it finds goes into fare memory and route memory, so
the next traveller's search tries the new winner first.

Routes scouted: active price alerts, plus the most-searched routes of the last
30 days. Each route gets one lean search (all slots = exploration).

Usage (daily, e.g. Render cron at night):
  python -m scripts.scout_routes
  python -m scripts.scout_routes --budget 100 --routes 5
  python -m scripts.scout_routes --route DFW-HYD --date 2027-06-10
"""
import argparse
import asyncio
import sys
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.main import build_services  # noqa: E402
from app.models import SearchRequest  # noqa: E402


def pick_routes(store, limit: int, today: date):
    """(origin, destination, date): alerts first, then the most-searched routes."""
    out, seen = [], set()
    for o, d, dep in store.execute(
            "SELECT origin, destination, MIN(depart_on) FROM watches WHERE active=1 AND depart_on >= ? "
            "GROUP BY origin, destination", (today.isoformat(),)):
        out.append((o, d, date.fromisoformat(dep)))
        seen.add((o, d))
    rows = store.execute(
        "SELECT origin, destination, COUNT(*) n, MIN(CASE WHEN depart_on >= ? THEN depart_on END) "
        "FROM fare_history WHERE source='search' AND ts >= ? GROUP BY origin, destination ORDER BY n DESC",
        (today.isoformat(), time.time() - 30 * 86400))
    for o, d, _, dep in rows:
        if (o, d) not in seen:
            out.append((o, d, date.fromisoformat(dep) if dep else today + timedelta(days=45)))
            seen.add((o, d))
    return out[:limit]


async def scout(engine, routes, budget: int, per_route: int) -> dict:
    counts = {"routes": 0, "requests": 0, "splices_found": 0, "skipped_budget": 0}
    for o, d, on in routes:
        if counts["requests"] + per_route > budget:
            counts["skipped_budget"] += 1
            continue
        try:
            res = await engine.search(SearchRequest(origin=o, destination=d, departure_date=on, stopover_mode=True))
        except Exception as e:
            print(f"  {o}-{d}: failed ({e})")
            continue
        counts["routes"] += 1
        counts["requests"] += res.outbound.provider_requests
        tried = [w.airport.iata for w in res.outbound.waypoints_considered if w.priced]
        won = sorted({i.waypoint.iata for i in res.outbound.itineraries})
        counts["splices_found"] += len(res.outbound.itineraries)
        print(f"  {o}-{d} {on}: tried {', '.join(tried) or '-'}; cheaper via {', '.join(won) or 'none'}")
    return counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, help="paid requests for this run")
    ap.add_argument("--routes", type=int, default=10, help="how many routes to scout")
    ap.add_argument("--route", help="scout one route, e.g. DFW-HYD")
    ap.add_argument("--date", help="departure date for --route (default: 45 days out)")
    args = ap.parse_args()
    s = get_settings()
    per_route = s.alert_requests_per_check
    # Every slot is an exploration slot: no past winners, no remembered favourites.
    s = replace(s, max_requests_per_direction=per_route, exploration_hubs=s.pass2_hubs, winner_slots=0)
    svc = build_services(s)
    if not svc["live"]:
        print("Note: no live flight provider configured; scouting simulated prices.")
    today = date.today()
    if args.route:
        o, d = args.route.upper().split("-")
        routes = [(o, d, date.fromisoformat(args.date) if args.date else today + timedelta(days=45))]
    else:
        routes = pick_routes(svc["store"], args.routes, today)
    print(f"Scouting {len(routes)} route(s)")
    print(asyncio.run(scout(svc["engine"], routes, args.budget or s.scout_request_budget, per_route)))


if __name__ == "__main__":
    main()
