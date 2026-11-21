"""Nearby airports: other airports serving the same metro area.

Leaving from Love Field instead of DFW, or landing at Gatwick instead of Heathrow, often
means different (low-cost) airlines and a cheaper ticket. Groups follow the airline
"city codes" (NYC, LON...), most useful alternates first. Airports not in a group fall
back to curated airports within NEARBY_KM.
"""
from typing import Dict, List

from . import geo
from .data.airports import AIRPORTS, Airport

METROS: List[List[str]] = [
    ["JFK", "EWR", "LGA"],                      # New York
    ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"],  # London
    ["DFW", "DAL"],                             # Dallas
    ["IAH", "HOU"],                             # Houston
    ["ORD", "MDW"],                             # Chicago
    ["IAD", "DCA", "BWI"],                      # Washington
    ["SFO", "OAK", "SJC"],                      # San Francisco Bay
    ["LAX", "LGB", "BUR", "SNA", "ONT"],        # Los Angeles
    ["MIA", "FLL", "PBI"],                      # South Florida
    ["BOS", "PVD", "MHT"],                      # Boston
    ["MCO", "SFB"],                             # Orlando
    ["DTW"], ["SEA"], ["ATL"],
    ["YYZ", "YTZ"],                             # Toronto
    ["MEX", "NLU"],                             # Mexico City
    ["GRU", "CGH", "VCP"],                      # Sao Paulo
    ["GIG", "SDU"],                             # Rio
    ["EZE", "AEP"],                             # Buenos Aires
    ["CDG", "ORY", "BVA"],                      # Paris
    ["MXP", "LIN", "BGY"],                      # Milan
    ["FCO", "CIA"],                             # Rome
    ["BRU", "CRL"],                             # Brussels
    ["ARN", "BMA", "NYO"],                      # Stockholm
    ["IST", "SAW"],                             # Istanbul
    ["SVO", "DME", "VKO"],                      # Moscow
    ["DXB", "SHJ", "AUH", "DWC"],               # Dubai (Sharjah, Abu Dhabi)
    ["HND", "NRT"],                             # Tokyo
    ["KIX", "ITM", "UKB"],                      # Osaka
    ["ICN", "GMP"],                             # Seoul
    ["PEK", "PKX"],                             # Beijing
    ["PVG", "SHA"],                             # Shanghai
    ["TPE", "TSA"],                             # Taipei
    ["BKK", "DMK"],                             # Bangkok
    ["KUL", "SZB"],                             # Kuala Lumpur
    ["CGK", "HLP"],                             # Jakarta
    ["BOM", "NMI"],                             # Mumbai
]
_GROUP: Dict[str, List[str]] = {code: g for g in METROS for code in g}
NEARBY_KM = 100.0


def nearby(ap: Airport, airports: Dict[str, Airport], limit: int = 2) -> List[Airport]:
    """Up to `limit` other airports in `ap`'s metro area that Splicer knows about."""
    group = _GROUP.get(ap.iata)
    if group is not None:
        codes = [c for c in group if c != ap.iata]
    else:   # no group: curated airports (real traffic figures) close by, busiest first
        codes = [a.iata for a in sorted(AIRPORTS.values(), key=lambda a: -a.pax_m)
                 if a.iata != ap.iata and geo.haversine_km(ap.point, a.point) <= NEARBY_KM]
    return [airports[c] for c in codes if c in airports and airports[c].scheduled][:limit]
