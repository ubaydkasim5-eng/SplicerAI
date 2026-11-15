"""Spherical geometry for corridor construction (Module B)."""
import math
from typing import List, Tuple

EARTH_RADIUS_KM = 6371.0088

Point = Tuple[float, float]  # (lat, lon) in degrees
BBox = Tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)


def haversine_km(a: Point, b: Point) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def initial_bearing(a: Point, b: Point) -> float:
    """Bearing from a towards b, radians clockwise from north."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return math.atan2(y, x)


def track_distances(a: Point, b: Point, p: Point) -> Tuple[float, float]:
    """Position of p relative to the great circle a->b.

    Returns (cross_track_km, along_track_km). Cross-track is unsigned. Along-track
    is measured from a in the direction of b and is negative when p lies behind a.
    """
    d13 = haversine_km(a, p) / EARTH_RADIUS_KM
    if d13 == 0:
        return 0.0, 0.0
    delta = initial_bearing(a, p) - initial_bearing(a, b)
    xt = math.asin(max(-1.0, min(1.0, math.sin(d13) * math.sin(delta))))
    ratio = max(-1.0, min(1.0, math.cos(d13) / max(1e-12, math.cos(xt))))
    at = math.acos(ratio)
    if math.cos(delta) < 0:
        at = -at
    return abs(xt) * EARTH_RADIUS_KM, at * EARTH_RADIUS_KM


def intermediate_point(a: Point, b: Point, fraction: float) -> Point:
    """Point at `fraction` of the way along the great circle from a to b."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = haversine_km(a, b) / EARTH_RADIUS_KM
    if d == 0:
        return a
    s1 = math.sin((1 - fraction) * d) / math.sin(d)
    s2 = math.sin(fraction * d) / math.sin(d)
    x = s1 * math.cos(lat1) * math.cos(lon1) + s2 * math.cos(lat2) * math.cos(lon2)
    y = s1 * math.cos(lat1) * math.sin(lon1) + s2 * math.cos(lat2) * math.sin(lon2)
    z = s1 * math.sin(lat1) + s2 * math.sin(lat2)
    return math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))


def corridor_half_width_km(distance_km: float, ratio: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, distance_km * ratio))


def corridor_bboxes(a: Point, b: Point, half_width_km: float, samples: int = 48) -> List[BBox]:
    """Bounding box(es) enclosing the great-circle path a->b padded by half_width_km.

    Great circles bulge poleward, so the box is built from sampled path points rather
    than the two endpoints. A corridor that crosses the antimeridian is returned as
    two boxes; one that wraps a pole spans all longitudes.
    """
    pts = [intermediate_point(a, b, i / samples) for i in range(samples + 1)]
    lats = [p[0] for p in pts]

    # Unwrap longitudes so consecutive samples never jump by more than 180 degrees.
    lons = [pts[0][1]]
    for _, lon in pts[1:]:
        prev = lons[-1]
        while lon - prev > 180:
            lon -= 360
        while lon - prev < -180:
            lon += 360
        lons.append(lon)

    pad_lat = math.degrees(half_width_km / EARTH_RADIUS_KM)
    min_lat = max(-90.0, min(lats) - pad_lat)
    max_lat = min(90.0, max(lats) + pad_lat)

    widest = max(abs(min_lat), abs(max_lat))
    cos_lat = math.cos(math.radians(widest))
    if widest >= 89.0 or cos_lat < 1e-3:
        return [(-180.0, min_lat, 180.0, max_lat)]
    pad_lon = pad_lat / cos_lat

    min_lon, max_lon = min(lons) - pad_lon, max(lons) + pad_lon
    if max_lon - min_lon >= 360:
        return [(-180.0, min_lat, 180.0, max_lat)]

    # Shift into [-180, 180) and split if the span crosses the antimeridian.
    shift = math.floor((min_lon + 180) / 360) * 360
    min_lon, max_lon = min_lon - shift, max_lon - shift
    if max_lon <= 180:
        return [(min_lon, min_lat, max_lon, max_lat)]
    return [(min_lon, min_lat, 180.0, max_lat), (-180.0, min_lat, max_lon - 360, max_lat)]


def in_bboxes(p: Point, boxes: List[BBox]) -> bool:
    lat, lon = p
    return any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for b in boxes)
