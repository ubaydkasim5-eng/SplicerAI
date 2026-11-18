"""Build app/data/airports_world.csv from OurAirports (public domain).

Keeps every airport a traveller could plausibly search for:
  * every large and medium airport with an IATA code, and
  * small airports and seaplane bases that OurAirports marks as having
    scheduled passenger service.

Airports without scheduled service stay searchable (OurAirports' flag is not
always right) but are marked `scheduled=0`, so they are never proposed as split
points and never cost a paid search on their own.

Usage (from backend/):
    curl -L -o /tmp/airports.csv \
      https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv
    python -m scripts.build_airports /tmp/airports.csv

Time zones come from `timezonefinder` when it is installed. Without it, an
airport keeps the zone it already had in the current CSV, and a new one takes
the zone of the nearest known airport in the same country (nearby airports
almost always share a zone).

`pax_m` (annual passengers, millions) is only a ranking prior: real values are
kept for the hand-curated seed airports, everything else gets a size-class
default. Fare memory and the route map outrank it once they have data.
"""
import csv
import sys
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from app.data.airports import AIRPORTS as SEED

OUT = Path(__file__).resolve().parents[1] / "app" / "data" / "airports_world.csv"

# Unmeasured airports rank below every measured hub (the smallest seed hub is ~7M).
DEFAULT_PAX = {"large_airport": 2.5, "medium_airport": 0.4, "small_airport": 0.1, "seaplane_base": 0.05}
NO_SERVICE_PAX = 0.02
ALWAYS = {"large_airport", "medium_airport"}            # kept even without the scheduled flag
IF_SCHEDULED = {"small_airport", "seaplane_base"}       # kept only with scheduled service
# OurAirports lists the town an airport sits in; travellers search for the city it serves.
CITY_FIX = {"ISB": "Islamabad"}

# Countries with no airport of known zone to borrow from (Ukraine's airports are all closed).
COUNTRY_ZONE = {"UA": "Europe/Kyiv", "IO": "Indian/Chagos"}
AIRPORT_ZONE = {"SIP": "Europe/Simferopol", "UKS": "Europe/Simferopol"}   # Crimea
SIZE = {"large_airport": "large", "medium_airport": "medium", "small_airport": "small", "seaplane_base": "seaplane"}


def _km(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    h = sin(radians(la2 - la1) / 2) ** 2 + cos(radians(la1)) * cos(radians(la2)) * sin(radians(lo2 - lo1) / 2) ** 2
    return 12742 * asin(sqrt(h))


class ZoneLookup:
    def __init__(self):
        try:
            from timezonefinder import TimezoneFinder
            self.tf = TimezoneFinder()
        except ImportError:
            self.tf = None
        self.known = {}       # iata -> tz, from the current CSV and the seed
        self.by_country = {}  # country -> [(lat, lon, tz)]
        if OUT.exists():
            with open(OUT, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    self._add(r["iata"], r["country"], float(r["lat"]), float(r["lon"]), r["tz"])
        for a in SEED.values():
            self._add(a.iata, a.country, a.lat, a.lon, a.tz)
        self.guessed = 0

    def _add(self, iata, country, lat, lon, tz):
        self.known[iata] = tz
        self.by_country.setdefault(country, []).append((lat, lon, tz))

    def zone(self, iata, country, lat, lon):
        if self.tf is not None:
            return self.tf.timezone_at(lng=lon, lat=lat)
        if iata in self.known:
            return self.known[iata]
        if iata in AIRPORT_ZONE:
            return AIRPORT_ZONE[iata]
        near = self.by_country.get(country)
        if not near:
            return COUNTRY_ZONE.get(country)
        self.guessed += 1
        return min(near, key=lambda p: _km((lat, lon), (p[0], p[1])))[2]


def main(src: str) -> None:
    zones = ZoneLookup()
    rows, skipped_tz = [], 0
    with open(src, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            iata = (r["iata_code"] or "").strip().upper()
            kind, scheduled = r["type"], r["scheduled_service"] == "yes"
            if len(iata) != 3 or not iata.isalpha():
                continue
            if not (kind in ALWAYS or (kind in IF_SCHEDULED and scheduled)):
                continue
            lat, lon = float(r["latitude_deg"]), float(r["longitude_deg"])
            seed = SEED.get(iata)
            tz = seed.tz if seed else zones.zone(iata, r["iso_country"], lat, lon)
            if not tz:
                skipped_tz += 1
                continue
            rows.append(
                {
                    "iata": iata,
                    "name": seed.name if seed else r["name"],
                    "city": seed.city if seed else CITY_FIX.get(iata) or (r["municipality"] or r["name"]),
                    "country": r["iso_country"],
                    "lat": round(lat, 5),
                    "lon": round(lon, 5),
                    "tz": tz,
                    "pax_m": seed.pax_m if seed else (DEFAULT_PAX[kind] if scheduled else NO_SERVICE_PAX),
                    "size": SIZE[kind],
                    "scheduled": 1 if (scheduled or seed) else 0,
                    # Old names and nicknames ("Bombay", "NYC"): searched, never shown.
                    "keywords": ", ".join(k.strip() for k in (r["keywords"] or "").split(",") if k.strip())[:160],
                }
            )
    # One row per code: prefer scheduled service, then the bigger airport.
    rank = {"large": 0, "medium": 1, "small": 2, "seaplane": 3}
    seen, unique = set(), []
    for row in sorted(rows, key=lambda x: (x["iata"], -x["scheduled"], rank[x["size"]])):
        if row["iata"] not in seen:
            seen.add(row["iata"])
            unique.append(row)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(unique[0].keys()), lineterminator="\r\n")
        w.writeheader()
        w.writerows(unique)
    print(f"wrote {len(unique)} airports to {OUT}")
    print(f"  scheduled service: {sum(r['scheduled'] for r in unique)}  | no scheduled service: "
          f"{sum(1 for r in unique if not r['scheduled'])}")
    print(f"  time zones: {'timezonefinder' if zones.tf else f'nearest known airport for {zones.guessed} new'}"
          f"; skipped without a zone: {skipped_tz}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/airports.csv")
