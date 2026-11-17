"""Build app/data/airports_world.csv from OurAirports (public domain).

Keeps every large/medium airport with scheduled passenger service and an IATA
code, and adds an IANA time zone computed offline from its coordinates.

Usage (from backend/):
    pip install timezonefinder
    curl -L -o /tmp/airports.csv \
      https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv
    python -m scripts.build_airports /tmp/airports.csv

`pax_m` (annual passengers, millions) is only a ranking prior: real values are
kept for the hand-curated seed airports, everything else gets a size-class
default. Fare memory and the route map outrank it once they have data.
"""
import csv
import sys
from pathlib import Path

from timezonefinder import TimezoneFinder

from app.data.airports import AIRPORTS as SEED

OUT = Path(__file__).resolve().parents[1] / "app" / "data" / "airports_world.csv"
DEFAULT_PAX = {"large_airport": 12.0, "medium_airport": 1.5}


def main(src: str) -> None:
    tf = TimezoneFinder()
    rows = []
    with open(src, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            iata = (r["iata_code"] or "").strip().upper()
            if r["type"] not in DEFAULT_PAX or r["scheduled_service"] != "yes":
                continue
            if len(iata) != 3 or not iata.isalpha():
                continue
            lat, lon = float(r["latitude_deg"]), float(r["longitude_deg"])
            seed = SEED.get(iata)
            tz = seed.tz if seed else tf.timezone_at(lng=lon, lat=lat)
            if not tz:
                continue
            rows.append(
                {
                    "iata": iata,
                    "name": seed.name if seed else r["name"],
                    "city": seed.city if seed else (r["municipality"] or r["name"]),
                    "country": r["iso_country"],
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                    "tz": tz,
                    "pax_m": seed.pax_m if seed else DEFAULT_PAX[r["type"]],
                    "size": "large" if r["type"] == "large_airport" else "medium",
                }
            )
    seen, unique = set(), []
    for row in sorted(rows, key=lambda x: (x["iata"], x["size"] != "large")):
        if row["iata"] not in seen:
            seen.add(row["iata"])
            unique.append(row)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(unique[0].keys()))
        w.writeheader()
        w.writerows(unique)
    print(f"wrote {len(unique)} airports to {OUT}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/airports.csv")
