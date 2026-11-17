"""Seed airport nodes.

Coordinates and time zones are real. `pax_m` (annual passengers, millions) is an
approximate traffic weight used only to rank candidate waypoints; replace it with
OAG/Cirium frequency data in production. This same list seeds the PostGIS
`airports` table (see db/seed.py).
"""
from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str
    lat: float
    lon: float
    tz: str
    pax_m: float
    scheduled: bool = True      # False: listed for search, never proposed as a split point
    keywords: str = ""          # old names and nicknames, for search only

    @property
    def point(self) -> Tuple[float, float]:
        return (self.lat, self.lon)

    @property
    def tier(self) -> int:
        """1 = mega hub, 2 = major, 3 = regional."""
        return 1 if self.pax_m >= 55 else 2 if self.pax_m >= 30 else 3

    @property
    def mct_minutes(self) -> int:
        """Baseline self-transfer minimum connection time.

        A self-transfer means reclaiming bags, changing terminals and clearing
        security again, so this is deliberately longer than a published airline MCT
        and grows with airport size.
        """
        return {1: 120, 2: 105, 3: 90}[self.tier]


_ROWS = [
    # North America
    ("JFK", "John F. Kennedy Intl", "New York", "US", 40.6413, -73.7781, "America/New_York", 62),
    ("EWR", "Newark Liberty Intl", "Newark", "US", 40.6895, -74.1745, "America/New_York", 49),
    ("BOS", "Logan Intl", "Boston", "US", 42.3656, -71.0096, "America/New_York", 41),
    ("IAD", "Washington Dulles Intl", "Washington", "US", 38.9531, -77.4565, "America/New_York", 25),
    ("ATL", "Hartsfield-Jackson Atlanta Intl", "Atlanta", "US", 33.6407, -84.4277, "America/New_York", 104),
    ("MIA", "Miami Intl", "Miami", "US", 25.7959, -80.2870, "America/New_York", 52),
    ("ORD", "O'Hare Intl", "Chicago", "US", 41.9742, -87.9073, "America/Chicago", 74),
    ("DFW", "Dallas/Fort Worth Intl", "Dallas", "US", 32.8998, -97.0403, "America/Chicago", 82),
    ("IAH", "George Bush Intercontinental", "Houston", "US", 29.9902, -95.3368, "America/Chicago", 46),
    ("DEN", "Denver Intl", "Denver", "US", 39.8561, -104.6737, "America/Denver", 78),
    ("PHX", "Phoenix Sky Harbor Intl", "Phoenix", "US", 33.4352, -112.0101, "America/Phoenix", 49),
    ("LAS", "Harry Reid Intl", "Las Vegas", "US", 36.0840, -115.1537, "America/Los_Angeles", 58),
    ("LAX", "Los Angeles Intl", "Los Angeles", "US", 33.9416, -118.4085, "America/Los_Angeles", 75),
    ("SFO", "San Francisco Intl", "San Francisco", "US", 37.6213, -122.3790, "America/Los_Angeles", 50),
    ("SEA", "Seattle-Tacoma Intl", "Seattle", "US", 47.4502, -122.3088, "America/Los_Angeles", 51),
    ("HNL", "Daniel K. Inouye Intl", "Honolulu", "US", 21.3187, -157.9225, "Pacific/Honolulu", 21),
    ("YYZ", "Toronto Pearson Intl", "Toronto", "CA", 43.6777, -79.6248, "America/Toronto", 45),
    ("YUL", "Montreal-Trudeau Intl", "Montreal", "CA", 45.4706, -73.7408, "America/Toronto", 21),
    ("YVR", "Vancouver Intl", "Vancouver", "CA", 49.1967, -123.1815, "America/Vancouver", 25),
    ("MEX", "Benito Juarez Intl", "Mexico City", "MX", 19.4361, -99.0719, "America/Mexico_City", 48),
    ("CUN", "Cancun Intl", "Cancun", "MX", 21.0365, -86.8771, "America/Cancun", 33),
    ("KEF", "Keflavik Intl", "Reykjavik", "IS", 63.9850, -22.6056, "Atlantic/Reykjavik", 8),
    # Latin America
    ("BOG", "El Dorado Intl", "Bogota", "CO", 4.7016, -74.1469, "America/Bogota", 40),
    ("PTY", "Tocumen Intl", "Panama City", "PA", 9.0714, -79.3835, "America/Panama", 18),
    ("LIM", "Jorge Chavez Intl", "Lima", "PE", -12.0219, -77.1143, "America/Lima", 23),
    ("GRU", "Sao Paulo-Guarulhos Intl", "Sao Paulo", "BR", -23.4356, -46.4731, "America/Sao_Paulo", 41),
    ("EZE", "Ministro Pistarini Intl", "Buenos Aires", "AR", -34.8222, -58.5358, "America/Argentina/Buenos_Aires", 11),
    ("SCL", "Arturo Merino Benitez Intl", "Santiago", "CL", -33.3930, -70.7858, "America/Santiago", 23),
    # Europe
    ("LHR", "Heathrow", "London", "GB", 51.4700, -0.4543, "Europe/London", 80),
    ("LGW", "Gatwick", "London", "GB", 51.1537, -0.1821, "Europe/London", 41),
    ("DUB", "Dublin", "Dublin", "IE", 53.4264, -6.2499, "Europe/Dublin", 33),
    ("CDG", "Charles de Gaulle", "Paris", "FR", 49.0097, 2.5479, "Europe/Paris", 67),
    ("AMS", "Schiphol", "Amsterdam", "NL", 52.3105, 4.7683, "Europe/Amsterdam", 62),
    ("FRA", "Frankfurt", "Frankfurt", "DE", 50.0379, 8.5622, "Europe/Berlin", 59),
    ("MUC", "Munich", "Munich", "DE", 48.3537, 11.7750, "Europe/Berlin", 37),
    ("ZRH", "Zurich", "Zurich", "CH", 47.4582, 8.5555, "Europe/Zurich", 29),
    ("MAD", "Adolfo Suarez Madrid-Barajas", "Madrid", "ES", 40.4983, -3.5676, "Europe/Madrid", 60),
    ("BCN", "Josep Tarradellas Barcelona-El Prat", "Barcelona", "ES", 41.2974, 2.0833, "Europe/Madrid", 50),
    ("LIS", "Humberto Delgado", "Lisbon", "PT", 38.7742, -9.1342, "Europe/Lisbon", 34),
    ("FCO", "Leonardo da Vinci-Fiumicino", "Rome", "IT", 41.8003, 12.2389, "Europe/Rome", 41),
    ("MXP", "Malpensa", "Milan", "IT", 45.6306, 8.7281, "Europe/Rome", 26),
    ("VIE", "Vienna Intl", "Vienna", "AT", 48.1103, 16.5697, "Europe/Vienna", 30),
    ("CPH", "Copenhagen", "Copenhagen", "DK", 55.6180, 12.6508, "Europe/Copenhagen", 27),
    ("ARN", "Stockholm Arlanda", "Stockholm", "SE", 59.6498, 17.9238, "Europe/Stockholm", 22),
    ("OSL", "Oslo Gardermoen", "Oslo", "NO", 60.1976, 11.1004, "Europe/Oslo", 25),
    ("HEL", "Helsinki-Vantaa", "Helsinki", "FI", 60.3172, 24.9633, "Europe/Helsinki", 15),
    ("WAW", "Warsaw Chopin", "Warsaw", "PL", 52.1657, 20.9671, "Europe/Warsaw", 19),
    ("ATH", "Athens Intl", "Athens", "GR", 37.9364, 23.9445, "Europe/Athens", 28),
    ("IST", "Istanbul", "Istanbul", "TR", 41.2753, 28.7519, "Europe/Istanbul", 76),
    # Middle East & Africa
    ("DXB", "Dubai Intl", "Dubai", "AE", 25.2532, 55.3657, "Asia/Dubai", 87),
    ("AUH", "Zayed Intl", "Abu Dhabi", "AE", 24.4330, 54.6511, "Asia/Dubai", 24),
    ("DOH", "Hamad Intl", "Doha", "QA", 25.2731, 51.6081, "Asia/Qatar", 46),
    ("JED", "King Abdulaziz Intl", "Jeddah", "SA", 21.6796, 39.1565, "Asia/Riyadh", 43),
    ("CAI", "Cairo Intl", "Cairo", "EG", 30.1219, 31.4056, "Africa/Cairo", 26),
    ("CMN", "Mohammed V Intl", "Casablanca", "MA", 33.3675, -7.5898, "Africa/Casablanca", 10),
    ("ADD", "Bole Intl", "Addis Ababa", "ET", 8.9779, 38.7993, "Africa/Addis_Ababa", 12),
    ("NBO", "Jomo Kenyatta Intl", "Nairobi", "KE", -1.3192, 36.9278, "Africa/Nairobi", 8),
    ("LOS", "Murtala Muhammed Intl", "Lagos", "NG", 6.5774, 3.3212, "Africa/Lagos", 7),
    ("JNB", "O. R. Tambo Intl", "Johannesburg", "ZA", -26.1392, 28.2460, "Africa/Johannesburg", 18),
    # Asia
    ("DEL", "Indira Gandhi Intl", "Delhi", "IN", 28.5562, 77.1000, "Asia/Kolkata", 72),
    ("BOM", "Chhatrapati Shivaji Maharaj Intl", "Mumbai", "IN", 19.0896, 72.8656, "Asia/Kolkata", 52),
    ("BLR", "Kempegowda Intl", "Bengaluru", "IN", 13.1986, 77.7066, "Asia/Kolkata", 37),
    ("SIN", "Changi", "Singapore", "SG", 1.3644, 103.9915, "Asia/Singapore", 59),
    ("KUL", "Kuala Lumpur Intl", "Kuala Lumpur", "MY", 2.7456, 101.7099, "Asia/Kuala_Lumpur", 47),
    ("BKK", "Suvarnabhumi", "Bangkok", "TH", 13.6900, 100.7501, "Asia/Bangkok", 52),
    ("CGK", "Soekarno-Hatta Intl", "Jakarta", "ID", -6.1256, 106.6559, "Asia/Jakarta", 49),
    ("MNL", "Ninoy Aquino Intl", "Manila", "PH", 14.5086, 121.0194, "Asia/Manila", 45),
    ("HKG", "Hong Kong Intl", "Hong Kong", "HK", 22.3080, 113.9185, "Asia/Hong_Kong", 40),
    ("TPE", "Taoyuan Intl", "Taipei", "TW", 25.0797, 121.2342, "Asia/Taipei", 35),
    ("ICN", "Incheon Intl", "Seoul", "KR", 37.4602, 126.4407, "Asia/Seoul", 56),
    ("NRT", "Narita Intl", "Tokyo", "JP", 35.7720, 140.3929, "Asia/Tokyo", 33),
    ("HND", "Haneda", "Tokyo", "JP", 35.5494, 139.7798, "Asia/Tokyo", 79),
    ("PVG", "Shanghai Pudong Intl", "Shanghai", "CN", 31.1443, 121.8083, "Asia/Shanghai", 54),
    ("PEK", "Beijing Capital Intl", "Beijing", "CN", 40.0799, 116.6031, "Asia/Shanghai", 53),
    ("CAN", "Guangzhou Baiyun Intl", "Guangzhou", "CN", 23.3924, 113.2988, "Asia/Shanghai", 63),
    # Oceania
    ("SYD", "Kingsford Smith", "Sydney", "AU", -33.9399, 151.1753, "Australia/Sydney", 39),
    ("MEL", "Melbourne", "Melbourne", "AU", -37.6690, 144.8410, "Australia/Melbourne", 35),
    ("AKL", "Auckland", "Auckland", "NZ", -37.0082, 174.7850, "Pacific/Auckland", 16),
]

AIRPORTS: Dict[str, Airport] = {r[0]: Airport(*r) for r in _ROWS}


# ----------------------------------------------------------------- world list

WORLD_CSV = __import__("pathlib").Path(__file__).with_name("airports_world.csv")


def load_world_airports(path=None) -> Dict[str, Airport]:
    """Every large/medium airport with scheduled service (~3,200), from OurAirports.

    Built by scripts/build_airports.py. Falls back to the 78-airport seed if the
    file is missing.
    """
    import csv

    p = path or WORLD_CSV
    try:
        with open(p, newline="", encoding="utf-8") as f:
            out = {
                r["iata"]: Airport(
                    r["iata"], r["name"], r["city"], r["country"],
                    float(r["lat"]), float(r["lon"]), r["tz"], float(r["pax_m"]),
                    r.get("scheduled", "1") != "0", r.get("keywords") or "",
                )
                for r in csv.DictReader(f)
            }
    except FileNotFoundError:
        return dict(AIRPORTS)
    # Curated seed rows win, but keep the world list's search keywords.
    from dataclasses import replace
    out.update({k: replace(a, keywords=out[k].keywords) if k in out else a for k, a in AIRPORTS.items()})
    return out
