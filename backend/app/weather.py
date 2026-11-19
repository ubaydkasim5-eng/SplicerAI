"""Weather and "bad day" risk at the connection airport.

Three layers, used together:

  1. Season      - how this airport's month compares with its year: January at
                   Chicago has more late arrivals and cancellations than May.
  2. Bad days    - delays are not independent. On a storm day the inbound flight
                   is late AND the outbound is more likely to be cancelled. Each
                   airport-month has a share of "bad days" and how much worse
                   flights do on them, so the two tickets fail together the way
                   they really do.
  3. Forecast    - within forecast range, the actual expected weather (snow,
                   thunderstorms...) replaces the seasonal chance of a bad day.

Layers 1 and 2 come from app/data/weather_us.csv.gz, built by
scripts/build_weather.py from free BTS flight records joined day by day with free
airport weather reports (Iowa Environmental Mesonet ASOS archive). Layer 3 comes
from a ForecastProvider: the National Weather Service (US, free) or Open-Meteo
(worldwide, paid commercial plan).

With no table loaded every multiplier is 1 and the chance of a bad day is 0, so
risk falls back to the flight history alone; nothing is invented.
"""
import csv
import gzip
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, Optional

import httpx

from .data.airports import Airport

TABLE = Path(__file__).parent / "data" / "weather_us.csv.gz"

# Worst first: a day is labelled by the worst weather reported during it.
CONDITIONS = ("thunderstorm", "freezing_rain", "snow", "low_visibility", "high_wind", "rain", "clear")
LABELS = {
    "thunderstorm": "thunderstorms", "freezing_rain": "freezing rain", "snow": "snow",
    "low_visibility": "fog or low visibility", "high_wind": "strong wind", "rain": "rain", "clear": "no major weather",
}
SHRINK = 20          # condition estimates with few days lean on the national figure


def classify(wxcodes: str = "", visibility_miles: Optional[float] = None,
             wind_kt: Optional[float] = None, gust_kt: Optional[float] = None) -> str:
    """Condition from one airport weather report (METAR present-weather codes, visibility, wind)."""
    wx = f" {(wxcodes or '').upper()} "
    if "TS" in wx:
        return "thunderstorm"
    if "FZRA" in wx or "FZDZ" in wx or " PL" in wx or "PL " in wx:
        return "freezing_rain"
    if "SN" in wx or "SG" in wx:
        return "snow"
    if visibility_miles is not None and visibility_miles < 1.0:
        return "low_visibility"
    if (gust_kt or 0) >= 35 or (wind_kt or 0) >= 25:
        return "high_wind"
    if "RA" in wx or "DZ" in wx:
        return "rain"
    return "clear"


def worst(conditions) -> str:
    seen = set(conditions)
    return next((c for c in CONDITIONS if c in seen), "clear")


@dataclass(frozen=True)
class DayRisk:
    """How the connection day is expected to go at one airport.

    p_bad              chance the day is a bad (disrupted) day
    late_mult_bad      late arrivals on a bad day, relative to this month's average
    cancel_mult_bad    cancellations on a bad day, relative to this month's average
    month_late_mult    this month's late arrivals relative to the airport's year
    month_cancel_mult  this month's cancellations relative to the airport's year
    """
    p_bad: float = 0.0
    late_mult_bad: float = 1.0
    cancel_mult_bad: float = 1.0
    month_late_mult: float = 1.0
    month_cancel_mult: float = 1.0
    note: Optional[str] = None
    source: str = "none"          # none | season | forecast
    base_p_bad: Optional[float] = None   # the month's historical share of bad days (set with a forecast)

    def normal_mult(self, bad_mult: float) -> float:
        """How a normal day compares with the month's average.

        Fixed from history (the month's own share of bad days), so a forecast only
        changes how likely a bad day is, not what bad and normal days look like.
        """
        p = self.p_bad if self.base_p_bad is None else self.base_p_bad
        if p <= 0 or p >= 1:
            return 1.0
        return max(0.0, (1 - p * bad_mult) / (1 - p))


NEUTRAL = DayRisk()


class WeatherTable:
    """Rows: month|IATA|MM -> season and bad-day figures; cond|IATA|condition (or cond|*|...) -> P(bad day)."""

    def __init__(self, path: Path = TABLE):
        self.path = path
        self.months: Dict[str, tuple] = {}
        self.conds: Dict[str, tuple] = {}
        self.loaded = False

    def load(self) -> "WeatherTable":
        if self.loaded:
            return self
        self.loaded = True
        if not self.path.exists():
            return self
        with gzip.open(self.path, "rt", newline="") as f:
            for r in csv.DictReader(line for line in f if not line.startswith("#")):
                key = r["key"]
                if key.startswith("month|"):
                    self.months[key] = (float(r["p_bad"]), float(r["late_mult_bad"]), float(r["cancel_mult_bad"]),
                                        float(r["month_late_mult"]), float(r["month_cancel_mult"]), int(r["days"]))
                elif key.startswith("cond|"):
                    self.conds[key] = (float(r["p_bad"]), int(r["days"]))
        return self

    def __len__(self) -> int:
        self.load()
        return len(self.months) + len(self.conds)

    def p_bad_given(self, iata: str, condition: str) -> Optional[float]:
        """Chance of a bad day given the weather, shrunk toward the national figure when data is thin."""
        self.load()
        local, national = self.conds.get(f"cond|{iata}|{condition}"), self.conds.get(f"cond|*|{condition}")
        if local and national:
            p, n = local
            w = n / (n + SHRINK)
            return w * p + (1 - w) * national[0]
        hit = local or national
        return hit[0] if hit else None

    def day(self, hub: Airport, on: date, forecast: Optional[str] = None) -> DayRisk:
        self.load()
        m = self.months.get(f"month|{hub.iata}|{on.month:02d}")
        if m is None:
            if forecast and forecast != "clear":
                p = self.p_bad_given(hub.iata, forecast)
                if p is not None:
                    return DayRisk(p_bad=p, note=f"Forecast at {hub.city}: {LABELS[forecast]}", source="forecast")
            return NEUTRAL
        p_bad, late_b, cancel_b, m_late, m_cancel, _ = m
        month = on.strftime("%B")
        if forecast:
            p = self.p_bad_given(hub.iata, forecast)
            if p is not None:
                note = (f"Forecast at {hub.city}: {LABELS[forecast]}" if forecast != "clear"
                        else f"Forecast at {hub.city}: no major weather expected")
                # The forecast replaces the seasonal chance of a bad day.
                return DayRisk(p, late_b, cancel_b, m_late, m_cancel, note, "forecast", base_p_bad=p_bad)
        note = None
        if m_late >= 1.15 or m_cancel >= 1.3:
            note = f"{month} is one of {hub.city}'s worse months for delays and cancellations"
        elif p_bad >= 0.08:
            note = f"About {round(p_bad * 100)}% of {month} days at {hub.city} are disrupted"
        return DayRisk(p_bad, late_b, cancel_b, m_late, m_cancel, note, "season")


# ------------------------------------------------------------------ forecasts

class ForecastProvider:
    """Expected condition at an airport on a date, or None when out of range or unknown."""
    name = "none"
    horizon_days = 0

    async def condition(self, airport: Airport, on: date, today: Optional[date] = None) -> Optional[str]:
        return None


class NoForecast(ForecastProvider):
    pass


class StaticForecast(ForecastProvider):
    """Fixed conditions, for tests and demos: {("ORD", date): "snow"}."""
    name = "static"
    horizon_days = 16

    def __init__(self, conditions: Dict[tuple, str]):
        self.conditions = conditions

    async def condition(self, airport, on, today=None):
        return self.conditions.get((airport.iata, on))


def _from_text(text: str) -> str:
    t = (text or "").lower()
    if "thunder" in t:
        return "thunderstorm"
    if "freezing" in t or "sleet" in t or "ice" in t:
        return "freezing_rain"
    if "snow" in t or "blizzard" in t:
        return "snow"
    if "fog" in t:
        return "low_visibility"
    if "wind" in t or "breezy" in t:
        return "high_wind"
    if "rain" in t or "shower" in t or "drizzle" in t:
        return "rain"
    return "clear"


class NWSForecast(ForecastProvider):
    """US National Weather Service (api.weather.gov): free, US airports only, about 7 days ahead.

    Not exercised by the test-suite (no live calls in tests).
    """
    name = "National Weather Service"
    horizon_days = 7

    def __init__(self, user_agent: str = "Splicer (contact@splicer.ai)"):
        self.client = httpx.AsyncClient(timeout=10.0, headers={"User-Agent": user_agent})
        self._grid: Dict[str, str] = {}
        self._cache: Dict[str, list] = {}

    async def condition(self, airport, on, today=None):
        if airport.country not in ("US", "PR"):
            return None
        today = today or date.today()
        if not 0 <= (on - today).days <= self.horizon_days:
            return None
        try:
            url = self._grid.get(airport.iata)
            if url is None:
                r = await self.client.get(f"https://api.weather.gov/points/{airport.lat:.4f},{airport.lon:.4f}")
                url = r.json()["properties"]["forecast"]
                self._grid[airport.iata] = url
            periods = self._cache.get(url)
            if periods is None:
                periods = (await self.client.get(url)).json()["properties"]["periods"]
                self._cache[url] = periods
        except Exception:
            return None
        day = [p for p in periods if p.get("startTime", "")[:10] == on.isoformat()]
        return worst(_from_text(p.get("shortForecast", "")) for p in day) if day else None


WMO = {95: "thunderstorm", 96: "thunderstorm", 99: "thunderstorm", 56: "freezing_rain", 57: "freezing_rain",
       66: "freezing_rain", 67: "freezing_rain", 71: "snow", 73: "snow", 75: "snow", 77: "snow", 85: "snow",
       86: "snow", 45: "low_visibility", 48: "low_visibility", 61: "rain", 63: "rain", 65: "rain", 51: "rain",
       53: "rain", 55: "rain", 80: "rain", 81: "rain", 82: "rain"}


class OpenMeteoForecast(ForecastProvider):
    """Open-Meteo (worldwide, about 16 days). Commercial use needs a paid plan and API key.

    Not exercised by the test-suite (no live calls in tests).
    """
    name = "Open-Meteo"
    horizon_days = 16

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.client = httpx.AsyncClient(timeout=10.0)

    async def condition(self, airport, on, today=None):
        today = today or date.today()
        if not 0 <= (on - today).days <= self.horizon_days:
            return None
        try:
            r = await self.client.get("https://customer-api.open-meteo.com/v1/forecast", params={
                "latitude": airport.lat, "longitude": airport.lon, "daily": "weather_code,wind_gusts_10m_max",
                "timezone": "auto", "start_date": on.isoformat(), "end_date": on.isoformat(), "apikey": self.api_key,
            })
            d = r.json()["daily"]
            code, gust = d["weather_code"][0], d["wind_gusts_10m_max"][0]
        except Exception:
            return None
        cond = WMO.get(int(code), "clear")
        if cond in ("clear", "rain") and gust is not None and gust >= 65:   # km/h, about 35 knots
            return "high_wind"
        return cond
