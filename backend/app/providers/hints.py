"""Cached fares from other sites, used as leads: never shown as bookable prices.

Travelpayouts' free Data API returns the cheapest prices Aviasales users found
recently. Those prices can be hours or days old, so Splicer only uses them to
say "this route has been seen cheaper elsewhere" next to its live price.

Off unless TRAVELPAYOUTS_TOKEN is set.
"""
import time
from datetime import date
from typing import Optional

import httpx

from ..models import PriceHint


class TravelpayoutsHints:
    name = "travelpayouts"
    URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
    SITE = "https://www.aviasales.com"

    def __init__(self, token: str, marker: Optional[str] = None):
        self.marker = marker
        self.client = httpx.AsyncClient(timeout=8.0, headers={"X-Access-Token": token})
        self._cache: dict = {}

    async def cheapest(self, origin: str, destination: str, out: date, back: Optional[date],
                       label: str) -> Optional[PriceHint]:
        """Cheapest cached fare for these exact dates, or None. Never raises."""
        key = (origin, destination, out, back)
        cached = self._cache.get(key)
        if cached and cached[0] > time.monotonic():
            hit = cached[1]
            return hit.model_copy(update={"label": label}) if hit else None
        params = {
            "origin": origin, "destination": destination, "departure_at": out.isoformat(),
            "currency": "usd", "sorting": "price", "limit": 1, "one_way": "false" if back else "true",
        }
        if back:
            params["return_at"] = back.isoformat()
        hint = None
        try:
            r = await self.client.get(self.URL, params=params)
            r.raise_for_status()
            rows = r.json().get("data") or []
            if rows:
                row = rows[0]
                url = None
                if row.get("link"):
                    url = self.SITE + row["link"] + (f"&marker={self.marker}" if self.marker else "")
                hint = PriceHint(
                    route=f"{origin} {'⇄' if back else '→'} {destination}",
                    label=label,
                    price=float(row["price"]),
                    currency="USD",
                    airline=row.get("airline"),
                    departs_on=(row.get("departure_at") or "")[:10] or None,
                    returns_on=(row.get("return_at") or "")[:10] or None,
                    source="Aviasales (cached)",
                    url=url,
                )
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            hint = None
        self._cache[key] = (time.monotonic() + 6 * 3600, hint)
        if len(self._cache) > 2000:
            self._cache.clear()
        return hint
