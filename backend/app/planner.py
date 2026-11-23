"""Pass 1: build a shortlist of split points for (almost) nothing.

No paid searches happen here. Three free sources compete for the slots:

  1. Fare memory  - airports with a stored price from the origin AND into the
                    destination. Ranked by the remembered total; the strategy's
                    "match both ends from fare memory".
  2. Route map    - airports with flights from the origin and to the destination,
                    even if Splicer has never priced them ("add airports with no
                    history yet").
  3. Corridor     - geometric prior along the great circle, so a cold start (no
                    memory, no route map) still works.

Before all three, transfer cities that already produced winning splices on this
route (wins.SpliceWins) take the first slots, and cities priced repeatedly on
the route without ever winning are skipped.

After fare memory, the usual connection hubs between the two ends' regions
(regions.REGION_HUBS: Doha, Dubai, Istanbul... for the US to India) get up to
region_hub_slots, so a cold start checks where trips really connect before the
geometric guess fills the rest.

A few slots are always reserved for airports with no price history, so fare
memory keeps growing instead of only re-checking past winners.
"""
import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

from . import geo, regions
from .config import Settings
from .data.airports import Airport
from .waypoints import InMemoryWaypointRepository, Waypoint, make_waypoint, rank_hubs


@dataclass(frozen=True)
class Candidate:
    waypoint: Waypoint
    selected_by: str                     # past_winner | fare_memory | route_map | corridor | hub | exploration
    est_usd_cents_pp: Optional[int] = None


class Pass1Planner:
    def __init__(self, settings: Settings, repo: InMemoryWaypointRepository, fare_memory=None, route_map=None,
                 wins=None):
        self.s = settings
        self.repo = repo
        self.memory = fare_memory
        self.routes = route_map
        self.wins = wins

    def _airport(self, iata: str) -> Optional[Airport]:
        try:
            return self.repo.get_airport(iata)
        except KeyError:
            return None

    def plan(self, origin: Airport, dest: Airport, on: date, baseline_usd_pp: Optional[int],
             slots: Optional[int] = None) -> List[Candidate]:
        s = self.s
        slots = slots or s.pass2_hubs
        chosen: Dict[str, Candidate] = {}
        too_expensive = set()          # recent repeat losers: skipped
        looked_dear = set()            # fare memory says too dear: deprioritised, not skipped
        last_priced = self.wins.last_priced(origin.iata, dest.iata) if self.wins is not None else {}

        # 0. Past winners on this route first; repeat losers never.
        if self.wins is not None:
            too_expensive |= self.wins.losers(origin.iata, dest.iata)
            winner_slots = min(s.winner_slots, max(0, slots - s.exploration_hubs))
            for h, rate, n_wins, best in self.wins.winners(origin.iata, dest.iata, on.month):
                if len(chosen) >= winner_slots:
                    break
                ap = self._airport(h)
                wp = make_waypoint(origin, dest, ap, s) if ap else None
                if wp:
                    chosen[h] = Candidate(wp, "past_winner")

        # 1. Fare memory: both ends priced before.
        out_mem = self.memory.from_origin(origin.iata, on) if self.memory else {}
        in_mem = self.memory.into_dest(dest.iata, on) if self.memory else {}
        remembered = sorted(
            ((out_mem[h] + in_mem[h], h) for h in set(out_mem) & set(in_mem) if h not in (origin.iata, dest.iata))
        )
        memory_slots = max(0, slots - s.exploration_hubs)
        for est, h in remembered:
            if len(chosen) >= memory_slots:
                break
            if h in chosen:
                continue
            if baseline_usd_pp is not None and est >= baseline_usd_pp * s.memory_slack:
                looked_dear.add(h)      # remembered as too dear: tried last, never banned (fares fall)
                continue
            ap = self._airport(h)
            wp = make_waypoint(origin, dest, ap, s) if ap else None
            if wp:
                chosen[h] = Candidate(wp, "fare_memory", est)

        # 1b. The usual connection hubs between the two regions (curated), most important first.
        region_target = min(max(0, slots - s.exploration_hubs), len(chosen) + s.region_hub_slots)
        region_cap = max(s.max_detour_ratio, s.gateway_max_detour)
        n_region = 0
        for h in regions.hubs_between(origin.country, dest.country):
            if len(chosen) >= region_target:
                break
            if h in chosen or h in too_expensive or h in looked_dear or h in (origin.iata, dest.iata):
                continue
            ap = self._airport(h)
            if ap is None:
                continue
            if self.routes is not None:     # the route map says it has no flights to one end: skip it
                if self.routes.weekly_frequency(origin, ap) == 0 or self.routes.weekly_frequency(ap, dest) == 0:
                    continue
            wp = make_waypoint(origin, dest, ap, s)
            if wp and wp.detour_ratio <= region_cap:
                chosen[h] = Candidate(wp, "region_hub")
                n_region += 1

        # 2 + 3. Unpriced candidates: route-map neighbours and the corridor prior, ranked together.
        pool: Dict[str, Candidate] = {}
        if self.routes is not None:
            both = set(self.routes.destinations_from(origin.iata)) & set(self.routes.origins_into(dest.iata))
            for h in both:
                ap = self._airport(h)
                if not ap:
                    continue
                f1 = self.routes.weekly_frequency(origin, ap)
                f2 = self.routes.weekly_frequency(ap, dest)
                freq = min(f1, f2) if f1 is not None and f2 is not None else None
                wp = make_waypoint(origin, dest, ap, s, freq)
                if wp:
                    pool[h] = Candidate(wp, "route_map")
        for wp in self.repo.find_waypoints(origin, dest, limit=s.prior_pool):
            pool.setdefault(wp.airport.iata, Candidate(wp, "corridor"))

        ranked = sorted(
            (c for h, c in pool.items() if h not in chosen and h not in too_expensive),
            key=lambda c: (c.waypoint.airport.iata in looked_dear, c.selected_by != "route_map",
                           -c.waypoint.traffic_score, c.waypoint.airport.iata),
        )
        hubs = [Candidate(w, "hub") for w in rank_hubs(origin, dest, self.repo.all_airports(), s)
                if w.airport.iata not in too_expensive]
        hubs.sort(key=lambda c: c.waypoint.airport.iata in looked_dear)

        # Exploration: reserved slots for the cities this route has never tried, then the ones
        # tried longest ago, so a newly cheap city is found within a few searches instead of never.
        # Fare memory and past winners can't crowd these out (they leave exploration_hubs free).
        if self.wins is not None and s.exploration_hubs > 0:
            fresh = {}
            for c in ranked + hubs:
                fresh.setdefault(c.waypoint.airport.iata, c)
            stale_first = sorted(
                (c for h, c in fresh.items() if h not in chosen),
                key=lambda c: (last_priced.get(c.waypoint.airport.iata, 0.0), -c.waypoint.traffic_score,
                               c.waypoint.airport.iata))
            target = min(slots, len(chosen) + s.exploration_hubs)
            for c in stale_first:
                if len(chosen) >= target:
                    break
                h = c.waypoint.airport.iata
                chosen[h] = Candidate(c.waypoint, "exploration", None)

        def take(c: Candidate, limit: int) -> None:
            if len(chosen) >= limit or c.waypoint.airport.iata in chosen:
                return
            h = c.waypoint.airport.iata
            never_priced = h not in out_mem and h not in in_mem
            label = "exploration" if c.selected_by != "hub" and never_priced and (out_mem or in_mem) else c.selected_by
            chosen[h] = Candidate(c.waypoint, label, None)

        # 4. Major hubs get their own slots, filled after the route-line picks so they
        #    add the off-line hubs (Istanbul, Doha...) rather than repeat Chicago.
        # Region hubs are big hubs too: they use up the hub allowance, not the route line's slots.
        hub_slots = max(0, min(s.hub_slots, int(slots * 0.4)) - n_region)
        for c in ranked:
            take(c, slots - hub_slots)
        for c in hubs:
            take(c, slots)
        for c in ranked:             # hubs ran out: give the slots back to the route line
            take(c, slots)

        # 5. Positioning gateways, on top of the slots: the big international airports of
        #    either end's country, even behind the origin (Dallas -> New York -> London).
        for w in self.gateways(origin, dest, skip=set(chosen) | too_expensive):
            chosen[w.airport.iata] = Candidate(w, "gateway")
        return list(chosen.values())

    def gateways(self, origin: Airport, dest: Airport, skip=frozenset()) -> List[Waypoint]:
        """Up to gateway_slots big airports in the origin's and destination's countries,
        alternating ends, busiest first. International trips only."""
        s = self.s
        if s.gateway_slots <= 0 or origin.country == dest.country:
            return []
        per_end = []
        dist = geo.haversine_km(origin.point, dest.point)
        for end, country in ((0, origin.country), (1, dest.country)):
            ws = []
            for a in self.repo.all_airports():
                if a.country != country or not a.scheduled or a.pax_m < s.gateway_min_pax_m or a.iata in skip:
                    continue
                # Only airports with real long-haul service, where we know them (no Las Vegas for India).
                if regions.is_long_haul_gateway(a.iata, a.country) is False:
                    continue
                # A positioning hop must leave you closer: no Phoenix on Dallas -> London.
                if geo.haversine_km(a.point, dest.point if end == 0 else origin.point) >= dist:
                    continue
                w = make_waypoint(origin, dest, a, s)
                if w and w.detour_ratio <= s.gateway_max_detour:
                    ws.append(w)
            # Big, and not too far out of the way: each extra 20% of detour halves the score.
            ws.sort(key=lambda w: (-math.log1p(w.airport.pax_m) * 0.5 ** ((w.detour_ratio - 1) / 0.2),
                                   w.airport.iata))
            per_end.append(ws)
        out: List[Waypoint] = []
        for pair in zip(*per_end):
            out.extend(pair)
        longer = max(per_end, key=len)
        out.extend(longer[len(min(per_end, key=len)):])
        return out[: s.gateway_slots]
