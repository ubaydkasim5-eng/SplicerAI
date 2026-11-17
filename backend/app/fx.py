"""Currency conversion so legs priced in different currencies can still be compared.

Live ECB reference rates via frankfurter.dev when reachable; otherwise a coarse
static fallback (good enough to rank, not to charge). Anything charged to a
traveller is always charged in the offer's own currency.
"""
import logging
from typing import Dict, Optional

import httpx

log = logging.getLogger("splicer.fx")

# Units of currency per 1 USD. Fallback only: refreshed from ECB data at startup.
_FALLBACK_PER_USD: Dict[str, float] = {
    "USD": 1.0, "EUR": 0.92, "GBP": 0.78, "CHF": 0.88, "SEK": 10.5, "NOK": 10.7, "DKK": 6.9,
    "PLN": 3.9, "CZK": 23.0, "HUF": 360.0, "TRY": 40.0, "INR": 86.0, "PKR": 280.0, "BDT": 120.0,
    "LKR": 300.0, "NPR": 137.0, "AED": 3.6725, "SAR": 3.75, "QAR": 3.64, "OMR": 0.385, "KWD": 0.307,
    "BHD": 0.376, "JOD": 0.709, "EGP": 50.0, "MAD": 9.8, "KES": 129.0, "NGN": 1550.0, "ZAR": 18.0,
    "ETB": 135.0, "THB": 33.0, "SGD": 1.33, "MYR": 4.4, "IDR": 16300.0, "PHP": 57.0, "VND": 26000.0,
    "HKD": 7.8, "TWD": 31.0, "CNY": 7.2, "JPY": 150.0, "KRW": 1400.0, "AUD": 1.53, "NZD": 1.7,
    "CAD": 1.38, "MXN": 18.5, "BRL": 5.5, "ARS": 1200.0, "CLP": 950.0, "COP": 4100.0, "PEN": 3.7,
}


class FxRates:
    def __init__(self, per_usd: Optional[Dict[str, float]] = None):
        self.per_usd = dict(per_usd or _FALLBACK_PER_USD)
        self.source = "static fallback"

    def refresh(self, timeout: float = 5.0) -> bool:
        try:
            r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"from": "USD"}, timeout=timeout)
            r.raise_for_status()
            rates = r.json()["rates"]
        except Exception as e:  # network down, rate limit, bad payload: keep fallback
            log.warning("FX refresh failed, using fallback rates: %s", e)
            return False
        self.per_usd.update({k.upper(): float(v) for k, v in rates.items()})
        self.per_usd["USD"] = 1.0
        self.source = "ECB via frankfurter.dev"
        return True

    def to_usd_cents(self, cents: int, currency: str) -> Optional[int]:
        rate = self.per_usd.get(currency.upper())
        return None if not rate else int(round(cents / rate))

    def convert_cents(self, cents: int, src: str, dst: str) -> Optional[int]:
        if src.upper() == dst.upper():
            return cents
        a, b = self.per_usd.get(src.upper()), self.per_usd.get(dst.upper())
        if not a or not b:
            return None
        return int(round(cents / a * b))
