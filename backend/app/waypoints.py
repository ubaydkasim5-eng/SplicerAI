"""Module B: dynamic corridor & proximity waypoint discovery.

Given origin A and destination B, build a corridor around the great-circle path
A->B and return the busiest transit airports inside it. Two interchangeable
repositories implement the spatial pre-selection:

  * InMemoryWaypointRepository - pure Python over the seed airport list.
  * PostGISWaypointRepository  - the same query pushed down to PostgreSQL/PostGIS.

Both hand their candidates to `rank_candidates`, so results are identical.
"""
import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from . import geo
from .config import Settings
from .data.airports import AIRPORTS, Airport


class UnknownAirport(KeyError):
    pass


class RouteGraph:
    """Flight-route edges between airport nodes.

    `weekly_frequency` returns nonstop flights per week from a to b, 0 if the
    route is known not to exist, or None when the graph has no data for it.
    """

    source = "none"

    def weekly_frequency(self, a: Airport, b: Airport) -> Optional[int]:
        return None


class MockRouteGraph(RouteGraph):
    """Edges of the simulated inventory, so the graph and the flights agree."""

    source = "mock schedule"

    def weekly_frequency(self, a: Airport, b: Airport) -> Optional[int]:
        from .providers.flights import MockFlightProvider

        return 7 * MockFlightProvider.daily_flights(a, b, geo.haversine_km(a.point, b.point))


class TableRouteGraph(RouteGraph):
    """Edges loaded from the PostGIS `flight_edges` table (summed over carriers).

    An empty table means "no data", not "no routes", so every lookup is unknown.
    """

    source = "flight_edges"

    def __init__(self, edges: Dict[Tuple[str, str], int]):
        self.edges = edges

    def weekly_frequency(self, a: Airport, b: Airport) -> Optional[int]:
        if not self.edges:
            return None
        return self.edges.get((a.iata, b.iata), 0)


@dataclass(frozen=True)
class Waypoint:
    airport: Airport
    cross_track_km: float
    along_track_km: float
    detour_ratio: float
    traffic_score: float
    weekly_frequency: Optional[int] = None


def rank_candidates(
    origin: Airport,
    dest: Airport,
    candidates: Iterable[Airport],
    settings: Settings,
    graph: Optional[RouteGraph] = None,
    limit: Optional[int] = None,
    traffic_weight: Optional[str] = None,
) -> List[Waypoint]:
    """Apply the corridor rules, then rank by proximity-weighted traffic.

    score = annual_passengers
            * exp(-(detour_ratio - 1) / detour_decay)          proximity
            * min(1, thinner_leg_weekly_flights / 21)           connectivity

    No airport is favoured for being a famous hub: any airport in the corridor
    competes. Being on the way matters more than being big, and when the route
    graph is known an airport only counts as a transit node if it has flights to
    BOTH ends, weighted by its thinner leg.
    """
    a, b = origin.point, dest.point
    dist = geo.haversine_km(a, b)
    half_width = geo.corridor_half_width_km(
        dist,
        settings.corridor_width_ratio,
        settings.corridor_min_half_width_km,
        settings.corridor_max_half_width_km,
    )
    out: List[Waypoint] = []
    for h in candidates:
        if h.iata in (origin.iata, dest.iata):
            continue
        d_ah, d_hb = geo.haversine_km(a, h.point), geo.haversine_km(h.point, b)
        if min(d_ah, d_hb) < settings.min_endpoint_distance_km:
            continue
        cross, along = geo.track_distances(a, b, h.point)
        # Measured from each end, so A->B and B->A always agree on who is "behind".
        behind_dest = geo.track_distances(b, a, h.point)[1]
        if cross > half_width or min(along, behind_dest) < -0.05 * dist:
            continue
        detour = (d_ah + d_hb) / dist if dist else float("inf")
        if detour > settings.max_detour_ratio:
            continue
        thinner = None
        connectivity = 1.0
        if graph is not None:
            f1, f2 = graph.weekly_frequency(origin, h), graph.weekly_frequency(h, dest)
            if f1 is not None and f2 is not None:
                thinner = min(f1, f2)
                if thinner == 0:
                    continue  # no edge to one end: not a transit node for this trip
                connectivity = min(1.0, thinner / settings.full_frequency_weekly)
        out.append(
            Waypoint(
                airport=h,
                cross_track_km=round(cross, 1),
                along_track_km=round(along, 1),
                detour_ratio=round(detour, 3),
                traffic_score=round(
                    _traffic(h.pax_m, traffic_weight or settings.prior_traffic_weight)
                    * math.exp(-(detour - 1) / settings.detour_decay)
                    * connectivity,
                    2,
                ),
                weekly_frequency=thinner,
            )
        )
    out.sort(key=lambda w: (-w.traffic_score, w.airport.iata))
    return out[: limit or settings.max_waypoints]


def rank_hubs(origin: Airport, dest: Airport, airports, settings: Settings) -> List[Waypoint]:
    """Major hubs worth trying even when they sit far off the great circle.

    Long-haul trips connect through a handful of big hubs (Istanbul, Doha, Dubai,
    London...) that are often 10-20% out of the way, which the corridor prior
    penalises too hard. Hubs are ranked by traffic with a much gentler detour
    penalty, never behind either end, and within the normal detour limit.
    """
    a, b = origin.point, dest.point
    dist = geo.haversine_km(a, b)
    if not dist:
        return []
    out: List[Waypoint] = []
    for h in airports:
        if not h.scheduled or h.pax_m < settings.hub_min_pax_m or h.iata in (origin.iata, dest.iata):
            continue
        d_ah, d_hb = geo.haversine_km(a, h.point), geo.haversine_km(h.point, b)
        if min(d_ah, d_hb) < settings.min_endpoint_distance_km:
            continue
        detour = (d_ah + d_hb) / dist
        if detour > settings.max_detour_ratio:
            continue
        cross, along = geo.track_distances(a, b, h.point)
        behind_dest = geo.track_distances(b, a, h.point)[1]
        if min(along, behind_dest) < -0.05 * dist:
            continue  # a backwards hop, e.g. Los Angeles on Dallas -> Islamabad
        out.append((d_ah, d_hb, Waypoint(
            airport=h, cross_track_km=round(cross, 1), along_track_km=round(along, 1),
            detour_ratio=round(detour, 3),
            traffic_score=round(math.log1p(h.pax_m) * math.exp(-(detour - 1) / settings.hub_detour_decay), 2),
        )))
    # Gateways first: the trips that matter connect at a big hub near one end
    # (Doha/Dubai for South Asia, Singapore for Australia), then the biggest by score.
    near_dest = [w for _, _, w in sorted(out, key=lambda t: (t[1], t[2].airport.iata))][:GATEWAYS]
    near_origin = [w for _, _, w in sorted(out, key=lambda t: (t[0], t[2].airport.iata))][:GATEWAYS]
    by_score = [w for _, _, w in sorted(out, key=lambda t: (-t[2].traffic_score, t[2].airport.iata))]
    ordered, seen = [], set()
    for w in [x for pair in zip(near_dest, near_origin) for x in pair] + near_dest + near_origin + by_score:
        if w.airport.iata not in seen:
            seen.add(w.airport.iata)
            ordered.append(w)
    return ordered


GATEWAYS = 3   # major hubs nearest each end that always get a hub slot when free


def _traffic(pax_m: float, weight: str) -> float:
    return math.log1p(pax_m) if weight == "log" else pax_m


def make_waypoint(origin: Airport, dest: Airport, h: Airport, settings: Settings,
                  weekly_frequency: Optional[int] = None) -> Optional[Waypoint]:
    """A Waypoint for an airport found by fare memory or the route map (may lie off-corridor)."""
    a, b = origin.point, dest.point
    dist = geo.haversine_km(a, b)
    if not dist or h.iata in (origin.iata, dest.iata):
        return None
    d_ah, d_hb = geo.haversine_km(a, h.point), geo.haversine_km(h.point, b)
    if min(d_ah, d_hb) < settings.min_endpoint_distance_km:
        return None
    detour = (d_ah + d_hb) / dist
    if detour > settings.max_candidate_detour:
        return None
    cross, along = geo.track_distances(a, b, h.point)
    return Waypoint(
        airport=h,
        cross_track_km=round(cross, 1),
        along_track_km=round(along, 1),
        detour_ratio=round(detour, 3),
        traffic_score=round(
            _traffic(h.pax_m, settings.prior_traffic_weight) * math.exp(-(detour - 1) / settings.detour_decay), 2
        ),
        weekly_frequency=weekly_frequency,
    )


class InMemoryWaypointRepository:
    source = "in-memory seed"

    def __init__(
        self,
        settings: Settings,
        airports: Optional[Dict[str, Airport]] = None,
        graph: Optional[RouteGraph] = None,
    ):
        self.settings = settings
        self.airports = airports or AIRPORTS
        self.graph = graph

    def get_airport(self, iata: str) -> Airport:
        try:
            return self.airports[iata]
        except KeyError:
            raise UnknownAirport(iata)

    def all_airports(self) -> List[Airport]:
        return list(self.airports.values())

    def find_waypoints(self, origin: Airport, dest: Airport, limit: Optional[int] = None) -> List[Waypoint]:
        s = self.settings
        dist = geo.haversine_km(origin.point, dest.point)
        half_width = geo.corridor_half_width_km(
            dist, s.corridor_width_ratio, s.corridor_min_half_width_km, s.corridor_max_half_width_km
        )
        boxes = geo.corridor_bboxes(origin.point, dest.point, half_width)
        inside = [ap for ap in self.airports.values() if ap.scheduled and geo.in_bboxes(ap.point, boxes)]
        return rank_candidates(origin, dest, inside, s, self.graph, limit=limit)


class PostGISWaypointRepository(InMemoryWaypointRepository):
    """Corridor pre-selection in PostGIS (schema in db/schema.sql).

    The bounding boxes hit the GiST index on `geom`; ST_DWithin on the geography
    column then keeps airports within the corridor half-width of the geodesic.
    """

    source = "postgis"

    _SQL = """
        WITH route AS (
            SELECT ST_MakeLine(o.geom, d.geom)::geography AS line
            FROM airports o, airports d
            WHERE o.iata = %(origin)s AND d.iata = %(dest)s
        )
        SELECT a.iata, a.name, a.city, a.country,
               ST_Y(a.geom) AS lat, ST_X(a.geom) AS lon, a.tz, a.pax_m
        FROM airports a, route r
        WHERE ({bbox_clause})
          AND ST_DWithin(a.geog, r.line, %(half_width_m)s)
    """

    def __init__(self, settings: Settings):
        import psycopg  # imported lazily so the mock stack has no DB dependency

        self._psycopg = psycopg
        self.settings = settings
        with psycopg.connect(settings.database_url) as conn:
            rows = conn.execute(
                "SELECT iata, name, city, country, ST_Y(geom), ST_X(geom), tz, pax_m FROM airports"
            ).fetchall()
            edges = conn.execute(
                "SELECT origin, destination, SUM(weekly_frequency)::int FROM flight_edges GROUP BY 1, 2"
            ).fetchall()
        self.airports = {r[0]: Airport(*r) for r in rows}
        self.graph = TableRouteGraph({(o, d): f for o, d, f in edges})

    def find_waypoints(self, origin: Airport, dest: Airport, limit: Optional[int] = None) -> List[Waypoint]:
        s = self.settings
        dist = geo.haversine_km(origin.point, dest.point)
        half_width = geo.corridor_half_width_km(
            dist, s.corridor_width_ratio, s.corridor_min_half_width_km, s.corridor_max_half_width_km
        )
        boxes = geo.corridor_bboxes(origin.point, dest.point, half_width)
        params = {"origin": origin.iata, "dest": dest.iata, "half_width_m": half_width * 1000}
        clauses = []
        for i, (min_lon, min_lat, max_lon, max_lat) in enumerate(boxes):
            clauses.append(
                f"a.geom && ST_MakeEnvelope(%(x0_{i})s, %(y0_{i})s, %(x1_{i})s, %(y1_{i})s, 4326)"
            )
            params.update({f"x0_{i}": min_lon, f"y0_{i}": min_lat, f"x1_{i}": max_lon, f"y1_{i}": max_lat})
        sql = self._SQL.format(bbox_clause=" OR ".join(clauses))
        with self._psycopg.connect(s.database_url) as conn:
            rows = conn.execute(sql, params).fetchall()
        return rank_candidates(origin, dest, [Airport(*r) for r in rows], s, self.graph, limit=limit)
