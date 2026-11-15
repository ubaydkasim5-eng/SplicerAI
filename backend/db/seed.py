"""Emit SQL that seeds the airports table from the in-repo airport list.

Usage (from backend/):  python -m db.seed | psql "$DATABASE_URL"
"""
from app.data.airports import AIRPORTS


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def main() -> None:
    print("BEGIN;")
    for a in AIRPORTS.values():
        print(
            "INSERT INTO airports (iata, name, city, country, geom, tz, pax_m) VALUES "
            f"({q(a.iata)}, {q(a.name)}, {q(a.city)}, {q(a.country)}, "
            f"ST_SetSRID(ST_MakePoint({a.lon}, {a.lat}), 4326), {q(a.tz)}, {a.pax_m}) "
            "ON CONFLICT (iata) DO UPDATE SET name = EXCLUDED.name, city = EXCLUDED.city, "
            "country = EXCLUDED.country, geom = EXCLUDED.geom, tz = EXCLUDED.tz, pax_m = EXCLUDED.pax_m;"
        )
    print("COMMIT;")


if __name__ == "__main__":
    main()
