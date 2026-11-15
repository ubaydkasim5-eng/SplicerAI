"""Module B: dynamic corridor & proximity waypoint discovery.

Given origin A and destination B, build a corridor around the great-circle path
A->B and return the busiest transit airports inside it. Two interchangeable
repositories implement the spatial pre-selection:

  * InMemoryWaypointRepository - pure Python over the seed airport list.
  * PostGISWaypointRepository  - the same query pushed down to PostgreSQL/PostGIS.

Both hand their candidates to `rank_candidates`, so results are identical.
"""
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from . import geo
from .config import Settings
from .data.airports import AIRPORTS, Airport


class UnknownAirport(KeyError):
    pass


@dataclass(frozen=True)
class Waypoint:
    airport: Airport
    cross_track_km: float
    along_track_km: float
    detour_ratio: float
    traffic_score: float


def rank_candidates(
    origin: Airport, dest: Airport, candidates: Iterable[Airport], settings: Settings
) -> List[Waypoint]:
    """Apply the corridor rules and rank by traffic, penalising detours."""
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
        if cross > half_width or not (-0.05 * dist <= along <= 1.05 * dist):
            continue
        detour = (d_ah + d_hb) / dist if dist else float("inf")
        if detour > settings.max_detour_ratio:
            continue
        out.append(
            Waypoint(
                airport=h,
                cross_track_km=round(cross, 1),
                along_track_km=round(along, 1),
                detour_ratio=round(detour, 3),
                traffic_score=round(h.pax_m / detour ** 3, 2),
            )
        )
    out.sort(key=lambda w: (-w.traffic_score, w.airport.iata))
    return out[: settings.max_waypoints]


class InMemoryWaypointRepository:
    source = "in-memory seed"

    def __init__(self, settings: Settings, airports: Optional[Dict[str, Airport]] = None):
        self.settings = settings
        self.airports = airports or AIRPORTS

    def get_airport(self, iata: str) -> Airport:
        try:
            return self.airports[iata]
        except KeyError:
            raise UnknownAirport(iata)

    def all_airports(self) -> List[Airport]:
        return list(self.airports.values())

    def find_waypoints(self, origin: Airport, dest: Airport) -> List[Waypoint]:
        s = self.settings
        dist = geo.haversine_km(origin.point, dest.point)
        half_width = geo.corridor_half_width_km(
            dist, s.corridor_width_ratio, s.corridor_min_half_width_km, s.corridor_max_half_width_km
        )
        boxes = geo.corridor_bboxes(origin.point, dest.point, half_width)
        inside = [ap for ap in self.airports.values() if geo.in_bboxes(ap.point, boxes)]
        return rank_candidates(origin, dest, inside, s)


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
        self.airports = {r[0]: Airport(*r) for r in rows}

    def find_waypoints(self, origin: Airport, dest: Airport) -> List[Waypoint]:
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
        return rank_candidates(origin, dest, [Airport(*r) for r in rows], s)
