"""Deep links for the launch model: the traveller books each ticket themselves.

Ignav offers carry exact-flight airline/OTA links. For any other source we fall
back to search deep links that open the same route and date on Google Flights
and Skyscanner, with the flight number shown so the traveller can pick it.
"""
from datetime import date, datetime
from typing import List
from urllib.parse import quote

from .models import BookingLink, FlightOffer


def search_links(offer: FlightOffer, on: date) -> List[BookingLink]:
    q = quote(f"Flights from {offer.origin} to {offer.destination} on {on.isoformat()} oneway")
    yymmdd = on.strftime("%y%m%d")
    return [
        BookingLink(provider_name="Google Flights", provider_type="search",
                    url=f"https://www.google.com/travel/flights?q={q}"),
        BookingLink(provider_name="Skyscanner", provider_type="search",
                    url=f"https://www.skyscanner.com/transport/flights/{offer.origin.lower()}/"
                        f"{offer.destination.lower()}/{yymmdd}/?adultsv2=1&rtn=0"),
    ]


def departure_date(offer: FlightOffer) -> date:
    try:
        return datetime.fromisoformat(offer.departs_local).date()
    except ValueError:
        return offer.departs_at.date()


def round_trip_links(origin: str, destination: str, out: date, back: date) -> List[BookingLink]:
    """Search links for the regular round-trip ticket on the same dates."""
    q = quote(f"Flights from {origin} to {destination} on {out.isoformat()} returning {back.isoformat()}")
    return [
        BookingLink(provider_name="Google Flights", provider_type="search",
                    url=f"https://www.google.com/travel/flights?q={q}"),
        BookingLink(provider_name="Skyscanner", provider_type="search",
                    url=f"https://www.skyscanner.com/transport/flights/{origin.lower()}/{destination.lower()}/"
                        f"{out.strftime('%y%m%d')}/{back.strftime('%y%m%d')}/?adultsv2=1&rtn=1"),
    ]
