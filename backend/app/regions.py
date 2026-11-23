"""Regions, the connection hubs that serve each pair of regions, and long-haul gateways.

Geometry alone is a weak guess at where cheap splices are: the shortest line
from Dallas to India crosses the Arctic, so it favours Oslo and Helsinki, while
real trips to India connect through the Gulf, Istanbul and the big European
hubs. This table writes that industry knowledge down.

  REGION_HUBS     the usual connection hubs between two regions (either
                  direction), most important first. The planner gives them
                  their own slots after past winners and remembered prices,
                  before geometry. Curated by hand: edit it as real searches
                  show which cities win.
  LONG_HAUL       airports with real long-haul international service, per
                  country. Positioning gateways must be on this list where a
                  country has one (no Las Vegas or Phoenix on a trip to India).
  region_of       country code -> region; unknown countries -> None.

Two-wave search also groups cities by region: if Gulf hubs win in wave 1,
wave 2 tries more Gulf and Middle East cities.
"""
from typing import Dict, FrozenSet, List, Optional, Tuple

_REGIONS: Dict[str, str] = {
    "north_america": "US CA",
    "latin_america": "MX GT BZ SV HN NI CR PA CU DO HT JM PR BS TT BB CO VE EC PE BO BR PY UY AR CL GY SR",
    "europe": "GB IE FR DE NL BE LU CH AT IT ES PT DK NO SE FI IS PL CZ SK HU SI HR BA RS ME MK AL GR BG RO "
              "MD UA BY LT LV EE TR CY MT",
    "middle_east": "AE QA SA OM BH KW JO IL LB IQ IR SY YE",
    "africa_north": "EG MA DZ TN LY SD",
    "africa_sub": "NG GH KE ET TZ UG RW ZA ZW ZM MZ AO SN CI CM CD MG MU BW NA ER SO DJ ML BF NE GN SL LR TG BJ GA CG",
    "south_asia": "IN PK BD LK NP MV BT AF",
    "southeast_asia": "TH VN PH MY SG ID KH LA MM BN TL",
    "east_asia": "JP KR CN TW HK MO MN",
    "oceania": "AU NZ FJ PG NC PF WS TO VU",
}
COUNTRY_REGION: Dict[str, str] = {c: r for r, cs in _REGIONS.items() for c in cs.split()}

# Unordered region pairs -> usual connection hubs, most important first.
_PAIRS: List[Tuple[str, str, str]] = [
    ("north_america", "south_asia", "DOH DXB AUH IST LHR FRA CDG AMS"),
    ("north_america", "middle_east", "IST LHR FRA CDG AMS MUC DOH DXB"),
    ("north_america", "southeast_asia", "ICN TPE NRT HND HKG SIN DOH DXB"),
    ("north_america", "east_asia", "ICN TPE NRT HND HKG YVR SEA SFO"),
    ("north_america", "europe", "KEF DUB LHR LGW AMS CDG FRA MAD LIS IST"),
    ("north_america", "africa_north", "CDG MAD LHR IST FRA AMS LIS"),
    ("north_america", "africa_sub", "ADD DOH DXB IST CDG LHR AMS FRA CMN JNB"),
    ("north_america", "oceania", "LAX SFO HNL YVR AKL SYD NAN"),
    ("north_america", "latin_america", "MIA IAH DFW ATL MEX PTY BOG LIM"),
    ("europe", "south_asia", "DOH DXB AUH IST MCT BAH"),
    ("europe", "southeast_asia", "DOH DXB AUH IST SIN BKK HKG KUL"),
    ("europe", "east_asia", "HEL IST DOH DXB ICN HKG TPE"),
    ("europe", "oceania", "SIN DOH DXB AUH HKG BKK KUL"),
    ("europe", "africa_sub", "ADD IST DOH DXB CMN NBO CAI LIS"),
    ("europe", "latin_america", "MAD LIS MIA BOG PTY GRU"),
    ("south_asia", "southeast_asia", "SIN BKK KUL"),
    ("south_asia", "east_asia", "SIN BKK HKG"),
    ("south_asia", "oceania", "SIN KUL BKK"),
    ("southeast_asia", "oceania", "SIN KUL BKK MNL"),
    ("east_asia", "oceania", "HKG SIN TPE ICN"),
]
REGION_HUBS: Dict[FrozenSet[str], List[str]] = {frozenset((a, b)): h.split() for a, b, h in _PAIRS}

_LONG_HAUL: Dict[str, str] = {
    "US": "JFK EWR ORD IAD ATL SFO LAX IAH DFW BOS SEA MIA DTW",
    "CA": "YYZ YVR YUL",
    "GB": "LHR LGW MAN",
    "IN": "DEL BOM BLR HYD MAA COK",
    "PK": "KHI LHE ISB",
    "AU": "SYD MEL BNE PER",
    "CN": "PEK PKX PVG CAN",
    "JP": "NRT HND KIX",
    "DE": "FRA MUC",
    "FR": "CDG",
    "BR": "GRU GIG",
    "MX": "MEX CUN",
    "PH": "MNL",
    "VN": "SGN HAN",
    "TH": "BKK",
}
LONG_HAUL: Dict[str, FrozenSet[str]] = {c: frozenset(a.split()) for c, a in _LONG_HAUL.items()}


def region_of(country: Optional[str]) -> Optional[str]:
    return COUNTRY_REGION.get((country or "").upper())


def hubs_between(origin_country: str, dest_country: str) -> List[str]:
    """The usual connection hubs for a trip between two countries' regions, most important first."""
    a, b = region_of(origin_country), region_of(dest_country)
    if not a or not b or a == b:
        return []
    return list(REGION_HUBS.get(frozenset((a, b)), []))


def is_long_haul_gateway(iata: str, country: str) -> Optional[bool]:
    """True / False where the country has a list; None where it doesn't (use the size rule)."""
    allowed = LONG_HAUL.get((country or "").upper())
    return None if allowed is None else iata in allowed
